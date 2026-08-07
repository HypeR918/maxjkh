# MAX webhook deployment

Set in `.env` on the VM:

```env
BOT_TRANSPORT=webhook
WEBHOOK_URL=https://bot.example.ru/webhook
WEBHOOK_SECRET=replace-with-a-long-random-secret
WEBHOOK_HOST=127.0.0.1
WEBHOOK_PORT=8080
```

Nginx should terminate TLS on public port 443 and proxy `/webhook` to `127.0.0.1:8080/webhook`. Use a trusted TLS certificate; do not expose the Python port publicly.

Activity is recorded from every real `message_created` event received from a group chat. The admin panel includes `Аналитика → Мониторинг чатов`, and `/activity_monitor` provides the same report. Use `Система → Проверка доступа бота` to distinguish a quiet chat from missing bot/admin access.
