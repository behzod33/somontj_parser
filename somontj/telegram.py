"""Отправка сообщений в Telegram через Bot API.

Токен бота и id чата читаются из TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID.
Fallback — secrets/telegram.json (создаёт владелец, см. scripts/telegram_setup.py):
    {
      "bot_token": "123456:ABC…",
      "chat_id": 123456789
    }
Токен нигде не печатается: адрес запроса с токеном в сообщения об ошибках не попадает.
"""

import json
import time
import urllib.error
import urllib.request
from typing import Any

from somontj import config

API_URL = "https://api.telegram.org/bot{token}/{method}"
TIMEOUT_SEC = 30


class TelegramError(Exception):
    """Telegram ответил ошибкой или недоступен."""


def read_secrets_file() -> dict[str, Any]:
    """Содержимое secrets/telegram.json или пустой словарь, если файла нет."""
    if not config.TELEGRAM_SECRETS.exists():
        return {}
    return json.loads(config.TELEGRAM_SECRETS.read_text(encoding="utf-8"))


def load_secrets() -> dict[str, Any]:
    """Токен бота и id чата: переменные окружения важнее файла secrets/telegram.json."""
    secrets = read_secrets_file()
    secrets["bot_token"] = config.TELEGRAM_BOT_TOKEN or secrets.get("bot_token")
    secrets["chat_id"] = config.TELEGRAM_CHAT_ID or secrets.get("chat_id")
    if not secrets.get("bot_token"):
        raise TelegramError(
            "Нет токена Telegram. Задайте TELEGRAM_BOT_TOKEN или запустите: "
            "python -m scripts.telegram_setup"
        )
    return secrets


def call(token: str, method: str, payload: dict[str, Any] | None = None) -> Any:
    """Вызов метода Bot API. При ответе 429 (слишком часто) ждёт, сколько скажет Telegram, и повторяет один раз."""
    body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    for attempt in (1, 2):
        request = urllib.request.Request(
            API_URL.format(token=token, method=method),
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
                answer = json.loads(response.read())
        except urllib.error.HTTPError as error:
            answer = json.loads(error.read() or b"{}")
            retry_after = (answer.get("parameters") or {}).get("retry_after")
            if error.code == 429 and retry_after and attempt == 1:
                time.sleep(float(retry_after) + 1)
                continue
            raise TelegramError(f"{method}: HTTP {error.code} {answer.get('description', '')}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            reason = getattr(error, "reason", error)
            raise TelegramError(f"{method}: Telegram недоступен ({reason})") from None
        if not answer.get("ok"):
            raise TelegramError(f"{method}: {answer.get('description', 'ошибка')}")
        return answer.get("result")
    raise TelegramError(f"{method}: не удалось после повтора")


def send_message(token: str, chat_id: int | str, text: str) -> None:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    call(token, "sendMessage", payload)


def send_photo(token: str, chat_id: int | str, photo_url: str, caption: str) -> None:
    """Фото по адресу (Telegram скачивает его сам) с подписью до 1024 символов."""
    call(token, "sendPhoto", {"chat_id": chat_id, "photo": photo_url, "caption": caption[:1024], "parse_mode": "HTML"})
