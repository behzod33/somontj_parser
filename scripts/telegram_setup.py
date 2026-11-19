"""ОТЧЁТ — подключение Telegram-бота для уведомлений.

Что сделать один раз:
    1. В Telegram написать @BotFather → /newbot → получить токен бота.
    2. Написать своему боту любое сообщение (например /start) — так бот узнает ваш чат.
    3. Запустить: python -m scripts.telegram_setup
       Скрипт запросит токен скрытым вводом, проверит его, найдёт id чата,
       запишет данные в secrets/telegram.json и пришлёт тестовое сообщение.
       Можно задать TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID: файл тогда не требуется.

Нужна сеть, где открыт api.telegram.org (из корпоративной сети Банка на 2026-11-19 — нет доступа).
"""

import getpass
import json
import os

from somontj import config, telegram


def find_chat_id(token: str) -> int:
    """id чата из последнего сообщения, которое написали боту."""
    updates = telegram.call(token, "getUpdates", {"limit": 100})
    chats = [
        update["message"]["chat"]["id"]
        for update in updates
        if "message" in update and "chat" in update["message"]
    ]
    if not chats:
        raise SystemExit("Боту ещё никто не писал. Напишите боту /start и запустите скрипт снова.")
    return chats[-1]


def main() -> None:
    config.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    if config.TELEGRAM_SECRETS.exists():
        secrets = json.loads(config.TELEGRAM_SECRETS.read_text(encoding="utf-8"))
    else:
        secrets = {}
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or secrets.get("bot_token")
    if not token:
        token = getpass.getpass("Токен от @BotFather (ввод скрыт): ").strip()
    if not token:
        raise SystemExit("Токен не введён")

    print("## 1. Проверка токена")
    try:
        bot = telegram.call(token, "getMe")
    except telegram.TelegramError as error:
        raise SystemExit(f"ОШИБКА Telegram: {error}") from None
    print(f"OK: бот @{bot.get('username')}")

    print("\n## 2. Чат")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID") or secrets.get("chat_id")
    if chat_id:
        secrets["chat_id"] = chat_id
        print(f"id чата: {chat_id}")
    else:
        try:
            secrets["chat_id"] = find_chat_id(token)
        except telegram.TelegramError as error:
            raise SystemExit(f"ОШИБКА Telegram: {error}") from None
        config.TELEGRAM_SECRETS.write_text(json.dumps(secrets, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK: id чата {secrets['chat_id']} записан в {config.TELEGRAM_SECRETS}")
    secrets["bot_token"] = token
    if not os.environ.get("TELEGRAM_BOT_TOKEN") or not os.environ.get("TELEGRAM_CHAT_ID"):
        config.TELEGRAM_SECRETS.write_text(
            json.dumps(secrets, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print("\n## 3. Тестовое сообщение")
    try:
        telegram.send_message(token, secrets["chat_id"], "✅ Уведомления somontj_parser подключены.")
    except telegram.TelegramError as error:
        raise SystemExit(f"ОШИБКА Telegram: {error}") from None
    print("OK: отправлено. Уведомления: python -m scripts.notify (или в составе run_all)")


if __name__ == "__main__":
    main()
