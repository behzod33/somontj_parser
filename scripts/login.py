"""ОТЧЁТ — вход в аккаунт somon.tj и сохранение сессии.

Открывает браузер Edge с сайтом. Вход выполняет владелец аккаунта сам: логин, пароль, код из SMS вводятся
только в окне браузера и нигде в коде не появляются.

Пока окно открыто, скрипт каждые несколько секунд:
    - сохраняет сессию (cookies, localStorage, IndexedDB) в secrets/somon_session.json;
    - проверяет, выполнен ли вход: запрос /api/v2/spa/users/config/ из страницы отвечает 200 (до входа — 401).
Как только вход подтверждён — сохраняет сессию последний раз и закрывает браузер.
Если окно закрыть раньше — остаётся последний сохранённый снимок сессии.

Запуск из корня проекта (нужно окружение .venv с playwright, см. requirements.txt):
    .venv\\Scripts\\python -m scripts.login
    .venv\\Scripts\\python -m scripts.login --timeout-min 20

Создаёт: secrets/somon_session.json (папка secrets/ в git не попадает).
"""

import argparse
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright

from somontj import config

# Проверка входа изнутри страницы: тем же способом, каким ходит сам сайт
LOGIN_CHECK_JS = """
async () => {
  const response = await fetch('/api/v2/spa/users/config/', {credentials: 'include'});
  return response.status;
}
"""


def is_logged_in(page: Page) -> bool:
    """True, если сайт считает пользователя вошедшим."""
    status = page.evaluate(LOGIN_CHECK_JS)
    return status == 200


def main() -> None:
    parser = argparse.ArgumentParser(description="Вход в аккаунт somon.tj")
    parser.add_argument("--timeout-min", type=int, default=config.LOGIN_TIMEOUT_MIN, help="сколько минут ждать входа")
    args = parser.parse_args()

    config.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.timeout_min * 60

    with sync_playwright() as playwright:
        browser_type = getattr(playwright, config.BROWSER_ENGINE)
        launch_options = {"headless": False}
        if config.BROWSER_EXECUTABLE:
            launch_options["executable_path"] = config.BROWSER_EXECUTABLE
        browser = browser_type.launch(**launch_options)
        context = browser.new_context(locale="ru-RU")
        page = context.new_page()
        page.goto(config.SITE_URL + "/")
        print("Открыт браузер. Войдите в аккаунт в окне сайта (кнопка «Войти»).")
        print(f"Жду до {args.timeout_min} мин; сессия сохраняется в {config.SESSION_PATH}")

        logged_in = False
        snapshots = 0
        while time.monotonic() < deadline:
            time.sleep(config.LOGIN_CHECK_EVERY_SEC)
            try:
                context.storage_state(path=config.SESSION_PATH, indexed_db=True)
                snapshots += 1
                logged_in = is_logged_in(page)
            except PlaywrightError:
                print("Окно браузера закрыто")
                break
            if logged_in:
                break

        if logged_in:
            context.storage_state(path=config.SESSION_PATH, indexed_db=True)
            print("OK: вход подтверждён (сайт отвечает 200 на запрос профиля)")
            browser.close()
        elif time.monotonic() >= deadline:
            print(f"Время ожидания ({args.timeout_min} мин) вышло, вход не подтверждён")
            browser.close()

    print(f"Снимков сессии сохранено: {snapshots}")
    print(f"Записано: {config.SESSION_PATH}")
    if not logged_in:
        print("ВНИМАНИЕ: вход не подтверждён проверкой. Если вы точно вошли — проверьте: python -m scripts.recon_auth")


if __name__ == "__main__":
    main()
