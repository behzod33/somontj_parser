"""ОТЧЁТ — скачивание фото объявлений рубрики в папку и запись путей в БД.

Задача: сохранить фото на диск (для модели) и связать каждый файл с объявлением в БД.
Источник: объявления в data/somon.db (raw_ads, их создаёт crawl_listing). Список фото берётся из карточки,
если она загружена, иначе из списка.
Какие объявления: по умолчанию — найденные последним обходом crawl_listing рубрики (с его фильтрами);
--all-ads — все объявления рубрики в БД.

Где лежат фото:
    data/photos/<id объявления>/<NN>_<id фото>.jpg   — NN = порядок фото в объявлении (01 — главное)
    таблица photos в БД: image_id, ad_id, position, source_url, file_path
    ads.photos_dir в чистом слое: data/photos/<id объявления>

Уже скачанные файлы повторно не качаются, поэтому скрипт можно прерывать и запускать снова.

Запуск из корня проекта:
    python -m scripts.download_photos --limit 3          # проба на 3 объявлениях
    python -m scripts.download_photos                    # все объявления рубрики 217
    python -m scripts.download_photos --size thumb       # только превью (webp, ~6 КБ)
"""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from somontj import client, config, db

# Какое поле фото брать и с каким расширением сохранять
PHOTO_SIZES = {
    "orig": ("orig", ".jpg"),  # оригинал, JPEG ~800×1200, ~115 КБ
    "thumb": ("url", ".webp"),  # превью, ~6 КБ
}


def photo_path(ad_id: int, position: int, image_id: int, extension: str) -> Path:
    """Путь файла фото: data/photos/<ad_id>/<NN>_<image_id><ext>."""
    return config.PHOTOS_DIR / str(ad_id) / f"{position:02d}_{image_id}{extension}"


def ad_images(row: sqlite3.Row) -> list[dict[str, Any]]:
    """Список фото объявления: из карточки, если она есть и не устарела, иначе из списка (он свежее)."""
    card_is_current = row["card_json"] is not None and row["card_outdated_at"] is None
    source_json = row["card_json"] if card_is_current else row["listing_json"]
    return json.loads(source_json).get("images") or []


def download_ad_photos(
    connection: sqlite3.Connection,
    ad_id: int,
    images: list[dict[str, Any]],
    url_field: str,
    extension: str,
) -> tuple[int, int, int, int]:
    """Скачивает фото одного объявления и пишет их в таблицу photos.

    Фото, которых в объявлении больше нет (автор заменил), убираются из таблицы photos; файлы остаются на диске.
    Возвращает (скачано, уже было, ошибок, убрано из таблицы).
    """
    downloaded = 0
    already_exists = 0
    errors = 0
    for position, image in enumerate(images, start=1):
        path = photo_path(ad_id, position, image["id"], extension)
        if path.exists():
            content = path.read_bytes()
            already_exists += 1
        else:
            try:
                content = client.fetch_bytes(image[url_field])
            except (client.NotFoundError, RuntimeError) as error:
                print(f"    ошибка: объявление {ad_id}, фото {position}: {error}")
                errors += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            downloaded += 1

        connection.execute(
            """
            INSERT OR REPLACE INTO photos (image_id, ad_id, position, source_url, file_path, downloaded_at, file_md5)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                image["id"],
                ad_id,
                position,
                image[url_field],
                path.relative_to(config.PROJECT_DIR).as_posix(),
                db.now_utc(),
                hashlib.md5(content).hexdigest(),  # для поиска одинаковых фото в разных объявлениях
            ),
        )

    current_ids = [image["id"] for image in images]
    placeholders = ", ".join("?" for _ in current_ids) or "NULL"
    removed = connection.execute(
        f"DELETE FROM photos WHERE ad_id = ? AND image_id NOT IN ({placeholders})",
        [ad_id, *current_ids],
    ).rowcount
    return downloaded, already_exists, errors, removed


def fill_missing_md5(connection: sqlite3.Connection) -> int:
    """Досчитывает хеш у фото, скачанных до появления колонки file_md5 (локально, без запросов к сайту)."""
    rows = connection.execute("SELECT image_id, file_path FROM photos WHERE file_md5 IS NULL").fetchall()
    filled = 0
    for row in rows:
        path = config.PROJECT_DIR / row["file_path"]
        if path.exists():
            md5 = hashlib.md5(path.read_bytes()).hexdigest()
            connection.execute("UPDATE photos SET file_md5 = ? WHERE image_id = ?", (md5, row["image_id"]))
            filled += 1
    connection.commit()
    return filled


def main() -> None:
    parser = argparse.ArgumentParser(description="Скачивание фото объявлений")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    parser.add_argument("--limit", type=int, default=None, help="сколько объявлений обработать (для пробы)")
    parser.add_argument("--size", choices=list(PHOTO_SIZES), default=config.DEFAULT_PHOTO_SIZE)
    parser.add_argument("--all-ads", action="store_true", help="все объявления рубрики, а не только последнего обхода")
    args = parser.parse_args()

    url_field, extension = PHOTO_SIZES[args.size]
    connection = db.connect()
    print(f"Досчитан хеш у ранее скачанных фото: {fill_missing_md5(connection)}")
    rows = db.select_rubric_ads(connection, args.rubric, args.all_ads)
    ads = [(row["ad_id"], ad_images(row)) for row in rows]
    ads_with_photos = [(ad_id, images) for ad_id, images in ads if images]
    print(f"Убрали без фото: {len(ads) - len(ads_with_photos)} (нечего скачивать)")
    selected = ads_with_photos[: args.limit] if args.limit else ads_with_photos
    print(f"Обрабатываем: {len(selected)} объявлений, фото: {sum(len(images) for _, images in selected)}")
    print(f"Размер: {args.size}; папка: {config.PHOTOS_DIR}\n")

    total_downloaded = 0
    total_existing = 0
    total_errors = 0
    total_removed = 0
    for number, (ad_id, images) in enumerate(selected, start=1):
        downloaded, existing, errors, removed = download_ad_photos(connection, ad_id, images, url_field, extension)
        total_downloaded += downloaded
        total_existing += existing
        total_errors += errors
        total_removed += removed
        if number % config.COMMIT_EVERY == 0 or number == len(selected):
            connection.commit()
            progress = f"скачано {total_downloaded}, было {total_existing}, ошибок {total_errors}"
            print(f"    {number}/{len(selected)}: {progress}")

    print(f"\nСкачано: {total_downloaded}; уже было: {total_existing}; ошибок: {total_errors}")
    print(f"Убрано из таблицы photos фото, которых в объявлении больше нет (автор заменил): {total_removed}")
    print(f"Записано: {config.PHOTOS_DIR} и таблица photos в {config.DB_PATH}")


if __name__ == "__main__":
    main()
