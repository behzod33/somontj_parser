"""ОТЧЁТ — подключение Telegram-бота для уведомлений.

Что сделать один раз:
    1. В Telegram написать @BotFather → /newbot → получить токен бота.
    2. Создать файл secrets/telegram.json (папка secrets/ в git не попадает):
           {
             "bot_token": "токен от BotFather"
           }
    3. Написать своему боту любое сообщение (например /start) — так бот узнает ваш чат.
    4. Запустить: python -m scripts.telegram_setup
       Скрипт проверит токен, найдёт id чата, запишет его в secrets/telegram.json и пришлёт тестовое сообщение.

Нужна сеть, где открыт api.telegram.org (из корпоративной сети Банка на 2026-11-19 — нет доступа).
"""

import json

from somontj import config, telegram


def find_chat_id(token: str) -> int:
    """id чата из последнего сообщения, которое написали боту."""
    updates = telegram.call(token, "getUpdates", {"limit": 100})
    chats = [
        update["message"]["chat"]["id"]
        for update in updates
        if "message" in update and "chat" in update["message"]
    ]
    assert chats, "Боту ещё никто не писал. Напишите своему боту /start и запустите скрипт снова."
    return chats[-1]


def main() -> None:
    secrets = telegram.load_secrets()
    token = secrets["bot_token"]

    print("## 1. Проверка токена")
    bot = telegram.call(token, "getMe")
    print(f"OK: бот @{bot.get('username')}")

    print("\n## 2. Чат")
    if secrets.get("chat_id"):
        print(f"id чата уже записан: {secrets['chat_id']}")
    else:
        secrets["chat_id"] = find_chat_id(token)
        config.TELEGRAM_SECRETS.write_text(json.dumps(secrets, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK: id чата {secrets['chat_id']} записан в {config.TELEGRAM_SECRETS}")

    print("\n## 3. Тестовое сообщение")
    telegram.send_message(token, secrets["chat_id"], "✅ Уведомления somontj_parser подключены.")
    print("OK: отправлено. Уведомления: python -m scripts.notify (или в составе run_all)")


if __name__ == "__main__":
    main()
