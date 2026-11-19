"""АНАЛИЗ — разведка закрытых данных с сессией аккаунта: откуда сайт берёт телефон, профиль автора, отзывы.

Открывает браузер Edge с сохранённой сессией (secrets/somon_session.json, её создаёт scripts/login.py)
и записывает все запросы сайта к своему API на шагах:
    1. главная — проверка, что сессия действует;
    2. страница объявления;
    3. нажатие кнопки показа телефона (одно нажатие — показ телефона на сайте лимитирован);
    4. страница автора (и вкладка отзывов, если есть).

В консоль выводятся только адреса запросов, коды ответов и названия полей — без значений (там телефоны).
Ответы JSON и снимки страниц сохраняются в data/recon/auth/ (папка data/ в git не попадает).

Запуск из корня проекта:
    .venv\\Scripts\\python -m scripts.recon_auth                 # объявление — последнее из БД
    .venv\\Scripts\\python -m scripts.recon_auth --ad-id 17595306 --headed
"""

import argparse
import json
import re
import sqlite3
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Response, sync_playwright

from somontj import config
from somontj.jsonfile import save_json

LOGIN_CHECK_JS = """
async () => {
  const response = await fetch('/api/v2/spa/users/config/', {credentials: 'include'});
  return response.status;
}
"""
PHONE_BUTTON_TEXT = re.compile(r"показать|позвонить|телефон|номер", re.IGNORECASE)
PHONE_PATTERN = re.compile(r"(\+?992|\b9\d{2})[\s\-]?\d{2,3}[\s\-]?\d{2}[\s\-]?\d{2}")
WAIT_AFTER_ACTION_MS = config.RECON_WAIT_AFTER_ACTION_MS


def pick_ad_id() -> int:
    """Объявление для проверки: самое новое из последнего обхода в БД."""
    connection = sqlite3.connect(config.DB_PATH)
    row = connection.execute(
        """
        SELECT a.ad_id FROM raw_ads a
        JOIN crawl_run_ads r ON r.ad_id = a.ad_id
        WHERE a.removed_at IS NULL
        ORDER BY r.run_id DESC, a.ad_id DESC LIMIT 1
        """,
    ).fetchone()
    assert row is not None, "В БД нет объявлений. Сначала: python -m scripts.run_all --limit 3"
    return int(row[0])


def ad_url(ad_id: int) -> str:
    """Адрес объявления из сохранённого списка (нужен slug)."""
    connection = sqlite3.connect(config.DB_PATH)
    row = connection.execute("SELECT listing_json FROM raw_ads WHERE ad_id = ?", (ad_id,)).fetchone()
    assert row is not None, f"Объявления {ad_id} нет в БД"
    slug = json.loads(row[0])["slug"]
    return f"{config.SITE_URL}/adv/{ad_id}_{slug}/"


class NetworkLog:
    """Собирает ответы сайта к своему API и сохраняет их по шагам."""

    def __init__(self) -> None:
        self.step = "start"
        self.pending: list[Response] = []
        self.records: list[dict[str, Any]] = []

    def on_response(self, response: Response) -> None:
        host = urlparse(response.url).netloc
        is_site_api = host.endswith("somon.tj") and "/api/" in response.url
        if is_site_api:
            self.pending.append(response)

    def flush(self) -> None:
        """Разбирает накопленные ответы текущего шага: сохраняет JSON, запоминает ключи."""
        for response in self.pending:
            parsed = urlparse(response.url)
            record: dict[str, Any] = {
                "step": self.step,
                "method": response.request.method,
                "path": parsed.path,
                "query": parsed.query,
                "status": response.status,
                "keys": [],
                "file": None,
            }
            content_type = response.headers.get("content-type", "")
            if "json" in content_type:
                try:
                    body = response.json()
                except (PlaywrightError, ValueError) as error:
                    # Тело ответа может быть уже недоступно после перехода на другую страницу
                    record["keys"] = [f"не прочитано: {type(error).__name__}"]
                else:
                    if isinstance(body, dict):
                        record["keys"] = list(body)[:25]
                    elif isinstance(body, list):
                        record["keys"] = [f"список[{len(body)}]"]
                    else:
                        record["keys"] = [f"значение типа {type(body).__name__}"]
                    number = len(self.records) + 1
                    safe_path = re.sub(r"[^a-zA-Z0-9]+", "_", parsed.path).strip("_")[:80]
                    file_path = config.AUTH_RECON_DIR / f"{number:03d}_{self.step}_{safe_path}.json"
                    save_json(body, file_path)
                    record["file"] = file_path.name
            self.records.append(record)
        self.pending = []

    def next_step(self, step: str) -> None:
        self.flush()
        self.step = step


def screenshot(page: Page, name: str) -> None:
    page.screenshot(path=str(config.AUTH_RECON_DIR / f"{name}.png"), full_page=True)


def click_phone_button(page: Page) -> str:
    """Нажимает кнопку показа телефона. Возвращает текст нажатой кнопки или пояснение."""
    candidates = page.get_by_role("button", name=PHONE_BUTTON_TEXT)
    if candidates.count() == 0:
        candidates = page.get_by_text(PHONE_BUTTON_TEXT)
    for index in range(candidates.count()):
        button = candidates.nth(index)
        if button.is_visible():
            text = button.inner_text().strip()[:40]
            button.click()
            page.wait_for_timeout(WAIT_AFTER_ACTION_MS)
            return text
    return "кнопка не найдена"


def find_author_link(page: Page) -> str | None:
    """Ссылка на страницу автора на странице объявления."""
    links = page.locator("a[href*='/author/']")
    if links.count() == 0:
        return None
    href = links.first.get_attribute("href")
    if not href:
        return None
    return href if href.startswith("http") else config.SITE_URL + href


def main() -> None:
    parser = argparse.ArgumentParser(description="Разведка закрытых данных с сессией аккаунта")
    parser.add_argument("--ad-id", type=int, default=None)
    parser.add_argument("--headed", action="store_true", help="показать окно браузера")
    args = parser.parse_args()

    assert config.SESSION_PATH.exists(), f"Нет сессии {config.SESSION_PATH}. Сначала: python -m scripts.login"
    config.AUTH_RECON_DIR.mkdir(parents=True, exist_ok=True)
    ad_id = args.ad_id or pick_ad_id()
    log = NetworkLog()

    with sync_playwright() as playwright:
        browser_type = getattr(playwright, config.BROWSER_ENGINE)
        launch_options: dict[str, Any] = {"headless": not args.headed}
        if config.BROWSER_EXECUTABLE:
            launch_options["executable_path"] = config.BROWSER_EXECUTABLE
        browser = browser_type.launch(**launch_options)
        context = browser.new_context(storage_state=config.SESSION_PATH, locale="ru-RU")
        page = context.new_page()
        page.on("response", log.on_response)

        print("## 1. Сессия")
        log.next_step("1_home")
        page.goto(config.SITE_URL + "/", wait_until="networkidle")
        status = page.evaluate(LOGIN_CHECK_JS)
        print(f"Запрос профиля из страницы: {status} ({'вход действует' if status == 200 else 'ВХОДА НЕТ'})")

        print(f"\n## 2. Объявление {ad_id}")
        log.next_step("2_ad")
        page.goto(ad_url(ad_id), wait_until="networkidle")
        screenshot(page, "2_ad")
        phones_before = len(PHONE_PATTERN.findall(page.inner_text("body")))

        print("\n## 3. Показ телефона")
        log.next_step("3_phone")
        clicked = click_phone_button(page)
        phones_after = len(PHONE_PATTERN.findall(page.inner_text("body")))
        print(f"Нажата кнопка: «{clicked}»")
        print(f"Похожих на телефон строк на странице: до {phones_before}, после {phones_after}")
        screenshot(page, "3_phone")

        print("\n## 4. Страница автора")
        log.next_step("4_author")
        author_url = find_author_link(page)
        if author_url is None:
            print("Ссылка на автора (/author/) на странице не найдена")
        else:
            print(f"Адрес: {urlparse(author_url).path}")
            page.goto(author_url, wait_until="networkidle")
            page.mouse.wheel(0, 5000)
            page.wait_for_timeout(WAIT_AFTER_ACTION_MS)
            reviews_tab = page.get_by_text(re.compile(r"отзыв", re.IGNORECASE))
            if reviews_tab.count() > 0 and reviews_tab.first.is_visible():
                reviews_tab.first.click()
                page.wait_for_timeout(WAIT_AFTER_ACTION_MS)
                print("Открыта вкладка отзывов")
            screenshot(page, "4_author")

        log.next_step("end")
        browser.close()

    print("\n## 5. Запросы сайта к API по шагам (без значений)")
    for record in log.records:
        query = f"?{record['query'][:60]}" if record["query"] else ""
        keys = ", ".join(record["keys"])
        print(f"  [{record['step']}] {record['method']} {record['status']} {record['path']}{query}")
        if keys:
            print(f"        поля: {keys}")
    save_json(log.records, config.AUTH_RECON_DIR / "requests_log.json")
    print(f"\nЗаписано: {config.AUTH_RECON_DIR} (ответы JSON, снимки страниц, requests_log.json)")


if __name__ == "__main__":
    main()
