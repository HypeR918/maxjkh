import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from maxapi.context import MemoryContext
from maxapi.methods.add_members_chat import AddMembersChat
from maxapi.types import MessageCallback, MessageCreated

from services.broadcast import BroadcastReport, broadcast_to_chat_ids, check_broadcast_rights
from services.get_members import get_chat_members


logger = logging.getLogger(__name__)

AdminChecker = Callable[[MessageCreated], Awaitable[bool]]
BroadcastReporter = Callable[[MessageCreated, BroadcastReport], Awaitable[None]]
TargetGetter = Callable[[], Iterable[int]] | Iterable[int]


async def start_broadcast_draft(
    event: MessageCallback,
    context: MemoryContext,
    text_state,
) -> None:
    await context.set_state(text_state)
    await event.message.delete()
    await event.message.answer(
        "Пожалуйста, введите текст, который нужно запостить"
        "(в случае отсутствия текста введите None или none):"
    )


async def save_broadcast_text(
    event: MessageCreated,
    context: MemoryContext,
    text_key: str,
    attachments_state,
) -> None:
    await context.update_data(**{text_key: event.message.body.text})
    await context.set_state(attachments_state)
    await event.message.answer(
        "Приложите фото (если есть).\n"
        "Или отправьте /skip, чтобы пропустить этот шаг."
    )


async def save_broadcast_attachments(
    event: MessageCreated,
    context: MemoryContext,
    attachments_key: str,
) -> None:
    await context.update_data(**{attachments_key: event.message.body.attachments})


async def finalize_broadcast_flow(
    event: MessageCreated,
    context: MemoryContext,
    db,
    require_admin: AdminChecker,
    send_broadcast_report: BroadcastReporter,
    text_key: str,
    attachments_key: str,
    targets: Iterable[tuple[str, TargetGetter]],
) -> None:
    data = await context.get_data()
    attachments = data.get(attachments_key, [])
    text_for_send = data.get(text_key) or ""
    if text_for_send.lower() == "none":
        text_for_send = ""

    try:
        from_user = getattr(event, "from_user", None)
        if not from_user:
            logger.warning("No from_user in broadcast flow (chat_id=%s)", event.chat_id)
            await event.message.answer("Cannot determine sender. Access denied.")
            return

        if not await require_admin(event):
            return

        await context.clear()
        chat_id = event.chat.chat_id
        user_id = getattr(from_user, "user_id", None)
        user_name = getattr(from_user, "first_name", None) or "None"
        user_surname = getattr(from_user, "last_name", None) or "None"

        db.save_message(chat_id, user_id, user_name, user_surname, text_for_send, attachments)
        await event.message.answer("Broadcast started...")

        combined_report = BroadcastReport()
        sent_chat_ids = set()
        for target_name, chat_ids in targets:
            if callable(chat_ids):
                chat_ids = chat_ids()

            chat_ids = list(dict.fromkeys(int(value) for value in chat_ids))
            chat_ids = [value for value in chat_ids if value not in sent_chat_ids]
            sent_chat_ids.update(chat_ids)

            if not chat_ids:
                await event.message.answer(f"No recipients found for {target_name}.")
                continue

            await event.message.answer(f"Получателей в группе {target_name}: {len(chat_ids)}")
            report = await broadcast_to_chat_ids(
                bot=event.bot,
                chat_ids=chat_ids,
                text=text_for_send,
                attachments=attachments,
                rights_checker=check_broadcast_rights,
                delay_seconds=0.2,
                actor_id=user_id,
            )
            combined_report.success.extend(report.success)
            combined_report.skipped.extend(report.skipped)
            combined_report.errors.extend(report.errors)

        await send_broadcast_report(event, combined_report)
    except Exception:
        logger.exception("Broadcast flow error")
        await event.message.answer("Broadcast failed. Try again later.")
    finally:
        await context.clear()
        await event.message.answer("Use /start to return to the menu.")


async def add_users_to_targets(
    event: MessageCreated,
    require_admin: AdminChecker,
    user_ids: Iterable[int],
    targets: Iterable[tuple[str, TargetGetter]],
) -> None:
    from_user = getattr(event, "from_user", None)
    if not from_user:
        logger.warning("No from_user in add-users flow (chat_id=%s)", event.chat_id)
        await event.message.answer("Cannot determine sender. Access denied.")
        return

    if not await require_admin(event):
        return

    if not user_ids:
        await event.message.answer("No users configured for adding.")
        return

    report: dict[str, list[dict[str, Any]]] = {
        "success": [],
        "errors": [],
        "skipped": [],
    }

    for target_name, chat_ids_getter in targets:
        chat_ids = chat_ids_getter() if callable(chat_ids_getter) else chat_ids_getter
        if not chat_ids:
            report["errors"].append({
                "chat_id": None,
                "user_id": None,
                "error": f"No recipients found for {target_name}",
            })
            continue

        for chat_id in chat_ids:
            try:
                members = await get_chat_members(event.bot, chat_id)
                owner_id = None
                chat_user_ids = set()

                for member in members:
                    chat_user_ids.add(member.user_id)
                    if member.is_owner:
                        owner_id = member.user_id

                for user_id in user_ids:
                    try:
                        if user_id == owner_id:
                            report["skipped"].append({
                                "chat_id": chat_id,
                                "user_id": user_id,
                                "reason": "owner",
                            })
                            continue

                        if user_id in chat_user_ids:
                            report["skipped"].append({
                                "chat_id": chat_id,
                                "user_id": user_id,
                                "reason": "already_member",
                            })
                            continue

                        adder = AddMembersChat(
                            bot=event.bot,
                            chat_id=chat_id,
                            user_ids=[user_id],
                        )
                        response = await adder.fetch()
                        if response.success is True:
                            report["success"].append({
                                "chat_id": chat_id,
                                "user_id": user_id,
                            })
                        elif response.success is False:
                            report["errors"].append({
                                "chat_id": chat_id,
                                "user_id": user_id,
                                "error": response.message or "Unknown error",
                            })
                        else:
                            report["errors"].append({
                                "chat_id": chat_id,
                                "user_id": user_id,
                                "error": f"Unexpected response: {response}",
                            })
                    except Exception as exc:
                        report["errors"].append({
                            "chat_id": chat_id,
                            "user_id": user_id,
                            "error": str(exc),
                        })
            except Exception as exc:
                logger.exception("Failed to inspect chat %s", chat_id)
                for user_id in user_ids:
                    report["errors"].append({
                        "chat_id": chat_id,
                        "user_id": user_id,
                        "error": f"Failed to inspect chat: {exc}",
                    })

            await asyncio.sleep(0.2)

    message = (
        "Add users report:\n\n"
        f"Added: {len(report['success'])}\n"
        f"Skipped: {len(report['skipped'])}\n"
        f"Errors: {len(report['errors'])}\n"
    )

    if report["errors"]:
        message += "\nErrors:\n"
        for err in report["errors"][:10]:
            message += f"- chat={err['chat_id']} user={err['user_id']}: {err['error']}\n"
        hidden_count = len(report["errors"]) - 10
        if hidden_count > 0:
            message += f"...and {hidden_count} more errors\n"

    await event.message.answer(message)
    await event.message.answer("Use /start to return to the menu.")
