import asyncio
import logging
from datetime import datetime
from typing import Iterable

from maxapi import Bot

from services.broadcast import broadcast_to_chat_ids


logger = logging.getLogger(__name__)


def resolve_scheduled_targets(db, target_type: str, target_filter: dict | None) -> Iterable[int]:
    target_filter = target_filter or {}

    if target_type == "chats":
        return db.get_chat_ids()
    if target_type == "channels":
        return db.get_chat_ids_by_title_no_keyword("Министерство")
    if target_type == "all":
        return [
            *db.get_chat_ids(),
            *db.get_chat_ids_by_title_no_keyword("Министерство"),
        ]
    if target_type == "area":
        area = target_filter.get("area")
        district = target_filter.get("district")
        if not area:
            return []
        return db.get_chat_ids_by_area(area=area, district=district)

    logger.warning("Unknown scheduled target_type=%s", target_type)
    return []


async def process_due_scheduled_posts(bot: Bot, db, limit: int = 20) -> int:
    posts = db.get_due_scheduled_posts(limit=limit)
    processed_count = 0

    for post in posts:
        post_id = post["id"]
        if not db.claim_scheduled_post(post_id):
            continue

        try:
            chat_ids = list(
                resolve_scheduled_targets(
                    db,
                    target_type=post["target_type"],
                    target_filter=post["target_filter"],
                )
            )
            if not chat_ids:
                db.update_scheduled_post_status(
                    post_id,
                    "failed",
                    error="No recipients found",
                )
                continue

            from services.get_members import is_admin

            report = await broadcast_to_chat_ids(
                bot=bot,
                chat_ids=chat_ids,
                text=post["text"] or "",
                attachments=post["attachments"] or [],
                rights_checker=is_admin,
                delay_seconds=0.2,
            )

            if report.error_count:
                status = "partial" if report.success_count else "failed"
                db.update_scheduled_post_status(
                    post_id,
                    status,
                    error=(
                        f"sent={report.success_count}, "
                        f"skipped={report.skipped_count}, "
                        f"errors={report.error_count}"
                    ),
                )
            else:
                db.update_scheduled_post_status(post_id, "sent")

            processed_count += 1
        except Exception as exc:
            logger.exception("Failed to process scheduled post id=%s", post_id)
            db.update_scheduled_post_status(post_id, "failed", error=str(exc))

    return processed_count


async def scheduled_posts_worker(
    bot: Bot,
    db,
    interval_seconds: int = 30,
) -> None:
    while True:
        try:
            processed_count = await process_due_scheduled_posts(bot, db)
            if processed_count:
                logger.info("Processed scheduled posts: %s", processed_count)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Scheduled posts worker iteration failed")

        await asyncio.sleep(interval_seconds)


def parse_schedule_command(args: str) -> tuple[str, datetime, str, dict | None]:
    parts = args.split(maxsplit=3)
    if len(parts) < 4:
        raise ValueError("not_enough_args")

    target = parts[0].strip()
    publish_at = datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M")
    text = parts[3]
    target_filter = None

    if target.startswith("area:"):
        area = target.removeprefix("area:").strip()
        if not area:
            raise ValueError("empty_area")
        target_type = "area"
        target_filter = {"area": area}
    else:
        target_type = target

    if target_type not in {"chats", "channels", "all", "area"}:
        raise ValueError("unknown_target")

    return target_type, publish_at, text, target_filter
