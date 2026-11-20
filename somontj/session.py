"""Сессия аккаунта для запросов, которым нужен вход (телефоны).

Сессию создаёт scripts/login.py (вход выполняет владелец аккаунта в браузере) и сохраняет
в secrets/somon_session.json. Здесь из неё берутся cookies сайта; браузер для запросов не нужен.
"""

from typing import Any

from somontj import client, config


def load_cookie() -> str:
    """Заголовок Cookie для somon.tj из сохранённой сессии."""
    assert config.SESSION_PATH.exists(), (
        f"Нет сессии {config.SESSION_PATH}. Войдите в аккаунт: .venv\\Scripts\\python -m scripts.login"
    )
    cookies = client.saved_session_cookies()
    names = {cookie["name"] for cookie in cookies}
    assert "sessionid" in names, "В сессии нет cookie sessionid — вход не выполнен. Запустите scripts.login"
    return client.cookie_header(cookies)


def check_cookie(cookie: str) -> None:
    """Проверяет, что сессия действует: сайт отдаёт профиль вошедшего пользователя."""
    try:
        client.fetch_json(config.API_URL + "/v2/spa/users/config/", cookie=cookie)
    except client.AuthRequiredError as error:
        raise SystemExit(
            f"Сессия не действует ({error}). Войдите заново: .venv\\Scripts\\python -m scripts.login",
        ) from error


def launch_browser(playwright: Any, headless: bool) -> Any:
    """Открывает браузер для входа в аккаунт (Playwright). Настройки — раздел auth в settings.json.

    browser_engine     — движок Playwright: chromium, firefox, webkit;
    browser_channel    — установленный браузер вместо скачанного Playwright, например msedge
                         (в сети Банка свой Chromium Playwright не скачивается: сеть подменяет SSL-сертификат);
    browser_executable — путь к exe браузера, если нужен конкретный файл.
    """
    browser_type = getattr(playwright, config.BROWSER_ENGINE)
    launch_options: dict[str, Any] = {"headless": headless}
    if config.BROWSER_CHANNEL:
        launch_options["channel"] = config.BROWSER_CHANNEL
    if config.BROWSER_EXECUTABLE:
        launch_options["executable_path"] = config.BROWSER_EXECUTABLE
    return browser_type.launch(**launch_options)
