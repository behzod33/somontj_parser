"""HTTP-запросы к сайту: пауза между запросами и повторы при ошибках."""

import email.utils
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from somontj import config

# Время последнего запроса, чтобы держать паузу между запросами
_last_request_time = 0.0

_SITE_HOST = urlparse(config.SITE_URL).netloc
# Сохранённая сессия для запросов к сайту без явного cookie: читается один раз за процесс
_auto_cookie: str | None = None
_auto_cookie_loaded = False


class NotFoundError(Exception):
    """Сервер ответил 404."""


class AuthRequiredError(Exception):
    """Сервер ответил 401/403 на запрос с сессией: сессия устарела или доступ закрыт."""


def _wait_before_request(delay_sec: float) -> None:
    """Ждёт, пока с прошлого запроса пройдёт delay_sec."""
    global _last_request_time
    passed = time.monotonic() - _last_request_time
    if passed < delay_sec:
        time.sleep(delay_sec - passed)
    _last_request_time = time.monotonic()


def saved_session_cookies() -> list[dict[str, Any]]:
    """Cookies somon.tj из сохранённой сессии (secrets/somon_session.json). Пусто, если сессии нет."""
    if not config.SESSION_PATH.exists():
        return []
    state = json.loads(config.SESSION_PATH.read_text(encoding="utf-8"))
    return [cookie for cookie in state.get("cookies", []) if cookie["domain"].endswith("somon.tj")]


def cookie_header(cookies: list[dict[str, Any]]) -> str:
    """Список cookies → значение заголовка Cookie."""
    return "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)


def _auto_session_cookie() -> str | None:
    """Cookie сохранённой сессии для обычных запросов к сайту или None.

    В сессии, помимо sessionid, лежит cf_clearance — без него Cloudflare иногда отвечает 429
    («Just a moment») даже на анонимные запросы, и повторы это не исправляют.
    Включается настройкой requests.use_saved_session (settings.json). Сессию создаёт scripts/login.py.
    """
    global _auto_cookie, _auto_cookie_loaded
    if _auto_cookie_loaded:
        return _auto_cookie
    _auto_cookie_loaded = True
    if not config.USE_SAVED_SESSION:
        return None
    cookies = saved_session_cookies()
    if cookies:
        _auto_cookie = cookie_header(cookies)
        print(f"  запросы к сайту идут с сохранённой сессией ({config.SESSION_PATH.name})")
    return _auto_cookie


def _drop_auto_cookie(status: int) -> None:
    """Сайт не принял сохранённую сессию — дальше обычные запросы идут без неё."""
    global _auto_cookie
    _auto_cookie = None
    print(f"  сохранённая сессия не принята сайтом ({status}) — дальше запросы без неё")


def _pause_after_429(error: urllib.error.HTTPError, attempt: int) -> float:
    """Пауза после ответа 429: из заголовка Retry-After (секунды или дата), иначе растущая.

    Не больше requests.max_retry_after_sec (settings.json).
    """
    pause = config.REQUEST_DELAY_SEC * 2 ** (attempt + 2)
    retry_after = (error.headers.get("Retry-After") or "").strip() if error.headers else ""
    if retry_after.isdigit():
        pause = float(retry_after)
    elif retry_after:
        try:
            retry_at = email.utils.parsedate_to_datetime(retry_after)
            pause = retry_at.timestamp() - time.time()
        except (TypeError, ValueError):
            pass  # заголовок не разобран — остаётся растущая пауза
    return min(max(pause, 1.0), config.MAX_RETRY_AFTER_SEC)


def _request(url: str, accept: str, cookie: str | None) -> urllib.request.Request:
    """Запрос с заголовками сайта; с cookie — ещё Cookie и Referer."""
    headers = {
        "User-Agent": config.USER_AGENT,
        "Accept": accept,
        "X-Lang": "ru",
    }
    if cookie:
        headers["Cookie"] = cookie
        headers["Referer"] = config.SITE_URL + "/"
    return urllib.request.Request(url, headers=headers)


def fetch_bytes(
    url: str,
    accept: str = "*/*",
    cookie: str | None = None,
    delay_sec: float | None = None,
) -> bytes:
    """Скачивает адрес. При сетевой ошибке и 429 повторяет с паузой, при 404 сразу падает.

    delay_sec — пауза перед запросом; по умолчанию requests.delay_sec (settings.json).

    cookie — заголовок Cookie сессии аккаунта (somontj/session.py); на 401/403 с ним — AuthRequiredError.
    Если cookie не передан, к запросам на основной сайт (не к CDN фото) подставляется сохранённая сессия
    (см. _auto_session_cookie). Если сайт её не принял (401/403), запрос повторяется без неё.
    """
    uses_auto_cookie = cookie is None and urlparse(url).netloc == _SITE_HOST
    last_error: Exception | None = None

    for attempt in range(1, config.MAX_RETRIES + 1):
        request_cookie = _auto_session_cookie() if uses_auto_cookie else cookie
        _wait_before_request(config.REQUEST_DELAY_SEC if delay_sec is None else delay_sec)
        try:
            request = _request(url, accept, request_cookie)
            with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT_SEC) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code == 404:
                raise NotFoundError(url) from error
            is_auth_error = error.code in (401, 403)
            if is_auth_error and cookie:
                raise AuthRequiredError(f"{error.code} {url}") from error
            if is_auth_error and uses_auto_cookie and request_cookie:
                _drop_auto_cookie(error.code)
                continue
            pause = config.REQUEST_DELAY_SEC * 2**attempt
            if error.code == 429:
                pause = _pause_after_429(error, attempt)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            pause = config.REQUEST_DELAY_SEC * 2**attempt

        if attempt < config.MAX_RETRIES:
            print(f"  повтор {attempt}/{config.MAX_RETRIES} через {pause:.0f} с: {url} ({last_error})")
            time.sleep(pause)

    raise RuntimeError(f"Не удалось загрузить {url}: {last_error}")


def fetch_json(url: str, cookie: str | None = None) -> Any:
    """Скачивает и разбирает JSON. cookie — сессия аккаунта, если запрос требует входа."""
    return json.loads(fetch_bytes(url, accept="application/json", cookie=cookie))


def fetch_text(url: str) -> str:
    """Скачивает текст (HTML, XML, robots.txt)."""
    return fetch_bytes(url, accept="text/html,application/xml,text/plain").decode("utf-8")
