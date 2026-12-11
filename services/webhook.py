import asyncio
import logging

from maxapi.webhook.aiohttp import AiohttpMaxWebhook

logger = logging.getLogger(__name__)


class BackgroundWebhook(AiohttpMaxWebhook):
    """Acknowledge delivery promptly and drain accepted updates on shutdown."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tasks = set()

    async def _dispatch(self, event_json):
        task = asyncio.create_task(super()._dispatch(event_json))
        self.tasks.add(task)
        task.add_done_callback(self._completed)
        return True

    def _completed(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Webhook update failed", exc_info=task.exception())

    async def run(self, **kwargs):
        try:
            await super().run(**kwargs)
        finally:
            if self.tasks:
                await asyncio.gather(*list(self.tasks), return_exceptions=True)
