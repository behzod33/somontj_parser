"""Сессия аккаунта для запросов, которым нужен вход (телефоны).

Сессию создаёт scripts/login.py (вход выполняет владелец аккаунта в браузере) и сохраняет
в secrets/somon_session.json. Здесь из неё берутся cookies сайта; браузер для запросов не нужен.
"""

import json

from somontj import client, config


def load_cookie() -> str:
    """Заголовок Cookie для somon.tj из сохранённой сессии."""
    assert config.SESSION_PATH.exists(), (
        f"Нет сессии {config.SESSION_PATH}. Войдите в аккаунт: .venv\\Scripts\\python -m scripts.login"
    )
    state = json.loads(config.SESSION_PATH.read_text(encoding="utf-8"))
    cookies = [cookie for cookie in state.get("cookies", []) if cookie["domain"].endswith("somon.tj")]
    names = {cookie["name"] for cookie in cookies}
    assert "sessionid" in names, "В сессии нет cookie sessionid — вход не выполнен. Запустите scripts.login"
    return "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)


def check_cookie(cookie: str) -> None:
    """Проверяет, что сессия действует: сайт отдаёт профиль вошедшего пользователя."""
    try:
        client.fetch_json(config.API_URL + "/v2/spa/users/config/", cookie=cookie)
    except client.AuthRequiredError as error:
        raise SystemExit(
            f"Сессия не действует ({error}). Войдите заново: .venv\\Scripts\\python -m scripts.login",
        ) from error
