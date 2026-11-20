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
from typing import Any

from somontj import config, telegram
from somontj.jsonfile import save_json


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


def ask_token(saved: dict[str, Any]) -> tuple[str, bool]:
    """Токен: из TELEGRAM_BOT_TOKEN, из файла или скрытым вводом. Возвращает (токен, записать ли в файл).

    Токен из переменной окружения в файл не копируется: он и так задан вне проекта.
    """
    if config.TELEGRAM_BOT_TOKEN:
        return config.TELEGRAM_BOT_TOKEN, False
    if saved.get("bot_token"):
        return str(saved["bot_token"]), True
    token = getpass.getpass("Токен от @BotFather (ввод скрыт): ").strip()
    if not token:
        raise SystemExit("Токен не введён")
    return token, True


def main() -> None:
    saved = telegram.read_secrets_file()
    token, keep_token_in_file = ask_token(saved)

    try:
        print("## 1. Проверка токена")
        bot = telegram.call(token, "getMe")
        print(f"OK: бот @{bot.get('username')}")

        print("\n## 2. Чат")
        chat_id = config.TELEGRAM_CHAT_ID or saved.get("chat_id") or find_chat_id(token)
        print(f"id чата: {chat_id}")

        print("\n## 3. Тестовое сообщение")
        telegram.send_message(token, chat_id, "✅ Уведомления somontj_parser подключены.")
        print("OK: отправлено")
    except telegram.TelegramError as error:
        raise SystemExit(f"ОШИБКА Telegram: {error}") from None

    # Файл нужен, только если что-то из настроек не задано переменными окружения
    to_save: dict[str, Any] = {}
    if keep_token_in_file:
        to_save["bot_token"] = token
    if not config.TELEGRAM_CHAT_ID:
        to_save["chat_id"] = chat_id
    if to_save:
        save_json(to_save, config.TELEGRAM_SECRETS)
        print(f"Записано: {config.TELEGRAM_SECRETS} ({', '.join(to_save)})")
    else:
        print("Токен и id чата заданы переменными окружения — файл не нужен")
    print("Уведомления: python -m scripts.notify (или в составе run_all)")


if __name__ == "__main__":
    main()
