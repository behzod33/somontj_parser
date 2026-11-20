"""АНАЛИЗ — локальный мини-сайт для просмотра и проверки скачанных данных (только читает БД).

Показывает, как сочетаются скачанные данные: объявление, его фото с диска, характеристики, автор, сырой JSON.
Работает только на этом компьютере (адрес 127.0.0.1), БД открывается только на чтение.
Страницы — в somontj/web/: список и CSV, объявление, автор, аналитика, проверка данных.

Запуск из корня проекта (после build_clean):
    python -m scripts.web
    python -m scripts.web --port 8080
Затем открыть в браузере: http://127.0.0.1:8000
Остановить: Ctrl+C.
"""

import argparse
import mimetypes
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from somontj import config
from somontj.web import (
    ad_page,
    apartments_page,
    check_page,
    history,
    history_page,
    list_page,
    seller_page,
    stats_page,
)


def open_read_only() -> sqlite3.Connection:
    """Подключение к БД только на чтение. Своё на каждый запрос (сервер многопоточный)."""
    connection = sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    # lower() в SQLite не понимает кириллицу — для поиска без учёта регистра берём Python
    connection.create_function("py_lower", 1, lambda text: text.lower() if isinstance(text, str) else text)
    return connection


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlparse(self.path)
        params = {key: values[0] for key, values in parse_qs(url.query).items() if values and values[0]}
        try:
            if url.path.startswith("/data/photos/"):
                self.send_photo(unquote(url.path))
                return
            if url.path == "/export.csv":
                with open_read_only() as connection:
                    content = list_page.export_csv(connection, params)
                self.send_content(200, "text/csv; charset=utf-8", content, filename="somon_ads.csv")
                return
            with open_read_only() as connection:
                page = self.render(url.path, params, connection)
            if page is None:
                self.send_text(404, "Не найдено")
            else:
                self.send_html(page)
        except ValueError as error:
            self.send_text(400, f"Неверный параметр: {error}")
        except KeyError as error:
            self.send_text(400, f"Не хватает параметра: {error}")

    def render(self, path: str, params: dict[str, str], connection: sqlite3.Connection) -> str | None:
        # История ваших обращений пишется в отдельный файл data/web_history.db (основная БД — только чтение)
        if path == "/":
            page = list_page.ads_list_page(connection, params)
            history.remember_search(path, params)
            return page
        if path == "/ad":
            ad_id = int(params["id"])
            page = ad_page.ad_page(connection, ad_id)
            if page is not None:
                history.remember_ad(ad_id)
            return page
        if path == "/seller":
            return seller_page.seller_page(connection, int(params["id"]))
        if path == "/apartments":
            return apartments_page.apartments_page(connection, params)
        if path == "/stats":
            page = stats_page.stats_page(connection, params)
            history.remember_search(path, params)
            return page
        if path == "/history":
            return history_page.history_page(connection, params)
        if path == "/check":
            return check_page.check_page(connection)
        return None

    def send_photo(self, url_path: str) -> None:
        """Отдаёт файл фото. Только из data/photos, выйти выше по папкам нельзя."""
        photos_dir = config.PHOTOS_DIR.resolve()
        file_path = (config.PROJECT_DIR / url_path.lstrip("/")).resolve()
        is_inside_photos = photos_dir in file_path.parents
        if not is_inside_photos or not file_path.is_file():
            self.send_text(404, "Фото не найдено")
            return
        content = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(file_path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        self.wfile.write(content)

    def send_content(self, status: int, content_type: str, content: bytes, filename: str | None = None) -> None:
        """Отправляет ответ. filename — отдать как файл для скачивания."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def send_html(self, page: str) -> None:
        self.send_content(200, "text/html; charset=utf-8", page.encode("utf-8"))

    def send_text(self, status: int, text: str) -> None:
        self.send_content(status, "text/plain; charset=utf-8", text.encode("utf-8"))

    def log_message(self, message_format: str, *args: object) -> None:
        """Короткий лог запросов в консоль: метод, адрес, код ответа."""
        print(f"    {self.command} {self.path} → {args[1] if len(args) > 1 else ''}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Локальный мини-сайт для проверки данных")
    parser.add_argument("--port", type=int, default=int(config.WEB["port"]))
    args = parser.parse_args()

    assert config.DB_PATH.exists(), f"Нет БД {config.DB_PATH}. Сначала: python -m scripts.run_all --limit 10"
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Мини-сайт: http://127.0.0.1:{args.port}  (БД {config.DB_PATH}, только чтение)")
    print("Остановить: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлен")


if __name__ == "__main__":
    main()
