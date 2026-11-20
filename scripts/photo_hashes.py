"""ОТЧЁТ — отпечатки фото (перцептивный хеш) для поиска одной квартиры в разных объявлениях.

Задача: найти объявления одной квартиры у разных авторов. Общих файлов фото у них нет — каждый автор
загружает свою копию, — но сами картинки похожи. По отпечатку (dHash, somontj/photo_hash.py) похожие фото
находятся даже после пережатия. Сами группы собирает build_clean (поля ads.duplicate_*).

Источник: фото объявлений из data/somon.db. Для каждого фото скачивается превью (~4 КБ) и в памяти
превращается в хеш, на диск не пишется. Всегда превью, а не скачанный оригинал: так все фото
сравниваются одинаково.
Планировки (is_flatplan) пропускаются: в одном доме они одинаковые у разных квартир.
Какие объявления: по умолчанию — найденные последним обходом crawl_listing; --all-ads — все объявления рубрики.
Сколько фото объявления: duplicates.photo_hashes_per_ad в settings.json (0 — все).

Уже посчитанные фото повторно не обрабатываются, поэтому скрипт можно прерывать и запускать снова.

Запуск из корня проекта (нужен Pillow из requirements.txt):
    .venv\\Scripts\\python -m scripts.photo_hashes --limit 20     # проба на 20 объявлениях
    .venv\\Scripts\\python -m scripts.photo_hashes                # все объявления последнего обхода
    .venv\\Scripts\\python -m scripts.photo_hashes --all-ads      # все объявления рубрики в БД

Пишет: таблица photo_hashes в data/somon.db. Затем: python -m scripts.build_clean
"""

import argparse
import sqlite3
from typing import Any

from somontj import client, config, db
from somontj.photo_hash import dhash


def photos_to_hash(images: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Фото объявления, которые нужно учитывать: без планировок, не больше photo_hashes_per_ad."""
    selected = [
        (position, image)
        for position, image in enumerate(images, start=1)
        if not image.get("is_flatplan")
    ]
    if config.PHOTO_HASHES_PER_AD:
        selected = selected[: config.PHOTO_HASHES_PER_AD]
    return selected


def hash_ad_photos(
    connection: sqlite3.Connection,
    ad_id: int,
    images: list[dict[str, Any]],
    known_ids: set[int],
) -> tuple[int, int, int]:
    """Считает хеши фото одного объявления. Возвращает (посчитано, уже были, ошибок)."""
    hashed = 0
    already = 0
    errors = 0
    for position, image in photos_to_hash(images):
        image_id = image["id"]
        if image_id in known_ids:
            already += 1
            continue
        try:
            content = client.fetch_bytes(image["url"], delay_sec=config.PHOTO_HASH_DELAY_SEC)
            value = dhash(content)
        except (client.NotFoundError, RuntimeError, OSError) as error:
            # OSError — Pillow не смог прочитать картинку
            print(f"    ошибка: объявление {ad_id}, фото {position}: {error}")
            errors += 1
            continue
        connection.execute(
            "INSERT OR REPLACE INTO photo_hashes (image_id, ad_id, position, dhash, hashed_at) VALUES (?, ?, ?, ?, ?)",
            (image_id, ad_id, position, value, db.now_utc()),
        )
        known_ids.add(image_id)
        hashed += 1
    return hashed, already, errors


def remove_replaced(connection: sqlite3.Connection, ad_id: int, images: list[dict[str, Any]]) -> int:
    """Убирает хеши фото, которых в объявлении больше нет (автор заменил фото)."""
    current_ids = [image["id"] for image in images]
    placeholders = ", ".join("?" for _ in current_ids) or "NULL"
    return connection.execute(
        f"DELETE FROM photo_hashes WHERE ad_id = ? AND image_id NOT IN ({placeholders})",
        [ad_id, *current_ids],
    ).rowcount


def main() -> None:
    parser = argparse.ArgumentParser(description="Отпечатки фото для поиска одной квартиры в разных объявлениях")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    parser.add_argument("--limit", type=int, default=None, help="сколько объявлений обработать (для пробы)")
    parser.add_argument("--all-ads", action="store_true", help="все объявления рубрики, а не только последнего обхода")
    args = parser.parse_args()

    connection = db.connect()
    rows = db.select_rubric_ads(connection, args.rubric, args.all_ads)
    ads = [(row["ad_id"], db.ad_images(row)) for row in rows]
    ads_with_photos = [(ad_id, images) for ad_id, images in ads if photos_to_hash(images)]
    print(f"Убрали без фото (или только планировки): {len(ads) - len(ads_with_photos)}")
    selected = ads_with_photos[: args.limit] if args.limit else ads_with_photos

    known_ids = {row["image_id"] for row in connection.execute("SELECT image_id FROM photo_hashes")}
    photos_total = sum(len(photos_to_hash(images)) for _, images in selected)
    print(f"Обрабатываем: {len(selected)} объявлений, фото: {photos_total}; уже посчитано в БД: {len(known_ids)}")
    per_ad = config.PHOTO_HASHES_PER_AD or "все"
    print(f"Фото на объявление: {per_ad}; пауза между превью: {config.PHOTO_HASH_DELAY_SEC} с\n")

    hashed_total = 0
    already_total = 0
    errors_total = 0
    removed_total = 0
    for number, (ad_id, images) in enumerate(selected, start=1):
        hashed, already, errors = hash_ad_photos(connection, ad_id, images, known_ids)
        hashed_total += hashed
        already_total += already
        errors_total += errors
        removed_total += remove_replaced(connection, ad_id, images)
        if number % config.COMMIT_EVERY == 0 or number == len(selected):
            connection.commit()
            progress = f"посчитано {hashed_total}, было {already_total}, ошибок {errors_total}"
            print(f"    {number}/{len(selected)}: {progress}")

    print(f"\nПосчитано: {hashed_total}; уже было: {already_total}; ошибок: {errors_total}")
    print(f"Убрано хешей фото, которых в объявлении больше нет: {removed_total}")
    print(f"Записано: таблица photo_hashes в {config.DB_PATH}. Дальше: python -m scripts.build_clean")


if __name__ == "__main__":
    main()
