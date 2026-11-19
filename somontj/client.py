"""HTTP-запросы к сайту: пауза между запросами и повторы при ошибках."""

import json
import email.utils
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from somontj import config

# Время последнего запроса, чтобы держать паузу между запросами
_last_request_time = 0.0

_SITE_HOST = urlparse(config.SITE_URL).netloc
_site_cookie: str | None = None
_site_cookie_loaded = False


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


def _site_session_cookie() -> str | None:
    """Cookie сохранённой сессии (secrets/somon_session.json), если она есть, иначе None.

    В ней, помимо sessionid, лежит cf_clearance — без него Cloudflare иногда отвечает 429 («Just a moment»)
    даже на анонимные запросы, и никакие повторы это не исправляют. Сессию создаёт scripts/login.py.
    Читается и кэшируется один раз за процесс.
    """
    global _site_cookie, _site_cookie_loaded
    if not _site_cookie_loaded:
        _site_cookie_loaded = True
        if config.SESSION_PATH.exists():
            state = json.loads(config.SESSION_PATH.read_text(encoding="utf-8"))
            cookies = [c for c in state.get("cookies", []) if c["domain"].endswith("somon.tj")]
            if cookies:
                _site_cookie = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
                print(f"  используется сохранённая сессия ({config.SESSION_PATH}) для обхода блокировок Cloudflare")
    return _site_cookie


def fetch_bytes(url: str, accept: str = "*/*", cookie: str | None = None) -> bytes:
    """Скачивает адрес. При сетевой ошибке повторяет с растущей паузой, при 404 сразу падает.

    cookie — заголовок Cookie сессии аккаунта (somontj/session.py). Если не передан явно, для запросов
    к основному сайту (не к CDN фото) подставляется сохранённая сессия, если она есть (см. _site_session_cookie).
    """
    if cookie is None and urlparse(url).netloc == _SITE_HOST:
        cookie = _site_session_cookie()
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
            if error.code == 429:
                retry_after = error.headers.get("Retry-After")
                try:
                    if retry_after is None:
                        raise ValueError
                    pause = max(1.0, float(retry_after))
                except (TypeError, ValueError):
                    retry_at = email.utils.parsedate_to_datetime(retry_after) if retry_after else None
                    pause = (
                        max(1.0, retry_at.timestamp() - time.time())
                        if retry_at is not None
                        else config.REQUEST_DELAY_SEC * 2 ** (attempt + 2)
                    )
                last_error = error
                if attempt < config.MAX_RETRIES:
                    print(f"  лимит сайта (429), пауза {pause:.0f} с: {url}")
                    time.sleep(min(pause, 120.0))
                    continue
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
