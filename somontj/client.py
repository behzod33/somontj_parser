"""HTTP-запросы к сайту: пауза между запросами и повторы при ошибках."""

import json
import time
import urllib.error
import urllib.request
from typing import Any

from somontj import config

# Время последнего запроса, чтобы держать паузу между запросами
_last_request_time = 0.0


class NotFoundError(Exception):
    """Сервер ответил 404."""


def _wait_before_request() -> None:
    """Ждёт, пока с прошлого запроса пройдёт REQUEST_DELAY_SEC."""
    global _last_request_time
    passed = time.monotonic() - _last_request_time
    if passed < config.REQUEST_DELAY_SEC:
        time.sleep(config.REQUEST_DELAY_SEC - passed)
    _last_request_time = time.monotonic()


class AuthRequiredError(Exception):
    """Сервер ответил 401/403 на запрос с сессией: сессия устарела или доступ закрыт."""


def fetch_bytes(url: str, accept: str = "*/*", cookie: str | None = None) -> bytes:
    """Скачивает адрес. При сетевой ошибке повторяет с растущей паузой, при 404 сразу падает.

    cookie — заголовок Cookie сессии аккаунта (somontj/session.py); без него запрос анонимный.
    """
    headers = {
        "User-Agent": config.USER_AGENT,
        "Accept": accept,
        "X-Lang": "ru",
    }
    if cookie:
        headers["Cookie"] = cookie
        headers["Referer"] = config.SITE_URL + "/"
    request = urllib.request.Request(url, headers=headers)
    last_error: Exception | None = None

    for attempt in range(1, config.MAX_RETRIES + 1):
        _wait_before_request()
        try:
            with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT_SEC) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise NotFoundError(url) from error
            if cookie and error.code in (401, 403):
                raise AuthRequiredError(f"{error.code} {url}") from error
            last_error = error
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error

        pause = config.REQUEST_DELAY_SEC * 2**attempt
        print(f"  повтор {attempt}/{config.MAX_RETRIES} через {pause:.0f} с: {url} ({last_error})")
        time.sleep(pause)

    raise RuntimeError(f"Не удалось загрузить {url}: {last_error}")


def fetch_json(url: str, cookie: str | None = None) -> Any:
    """Скачивает и разбирает JSON. cookie — сессия аккаунта, если запрос требует входа."""
    return json.loads(fetch_bytes(url, accept="application/json", cookie=cookie))


def fetch_text(url: str) -> str:
    """Скачивает текст (HTML, XML, robots.txt)."""
    return fetch_bytes(url, accept="text/html,application/xml,text/plain").decode("utf-8")
