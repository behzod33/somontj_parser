"""ОТЧЁТ — сбор подробных карточек объявлений и профилей продавцов в БД (сырой слой).

Задача: дополнить объявления полями, которых нет в списке (breadcrumbs с числом комнат, whatsapp, viber,
цена за м², данные компании продавца), и загрузить публичные профили продавцов.
Берёт только то, чего ещё нет в БД, поэтому скрипт можно прерывать и запускать снова.
Карточки объявлений, которые изменились после загрузки (raw_ads.card_outdated_at, ставит crawl_listing),
загружаются заново.

Какие объявления: по умолчанию — найденные последним обходом crawl_listing этой рубрики (то есть с теми же
фильтрами). --all-ads — все объявления рубрики в БД.

Запуск из корня проекта (после crawl_listing):
    python -m scripts.crawl_details --limit 20     # проба
    python -m scripts.crawl_details                # всё недостающее по последнему обходу рубрики 217
    python -m scripts.crawl_details --all-ads      # всё недостающее по рубрике 217

Пишет в data/somon.db:
    raw_ads.card_json    — карточка объявления
    raw_sellers          — профиль продавца
"""

import argparse
import json
import sqlite3

from somontj import api, client, config, db


def load_cards(connection: sqlite3.Connection, ads: list[sqlite3.Row], limit: int | None) -> None:
    print("## 1. Карточки объявлений")
    without_card = [row["ad_id"] for row in ads if row["card_json"] is None]
    outdated = [row["ad_id"] for row in ads if row["card_json"] is not None and row["card_outdated_at"] is not None]
    ad_ids = (without_card + outdated)[:limit]
    print(f"Без карточки: {len(without_card)}; карточка устарела (объявление изменилось): {len(outdated)}")
    print(f"Загружаем: {len(ad_ids)}")

    loaded = 0
    not_found = 0
    for number, ad_id in enumerate(ad_ids, start=1):
        try:
            card = api.get_item_card(ad_id)
            connection.execute(
                "UPDATE raw_ads SET card_json = ?, card_fetched_at = ?, card_outdated_at = NULL WHERE ad_id = ?",
                (db.to_json_text(card), db.now_utc(), ad_id),
            )
            loaded += 1
        except client.NotFoundError:
            # Карточки нет — объявление сняли после обхода списка
            connection.execute("UPDATE raw_ads SET removed_at = ? WHERE ad_id = ?", (db.now_utc(), ad_id))
            not_found += 1
        if number % config.COMMIT_EVERY == 0 or number == len(ad_ids):
            connection.commit()
            print(f"    {number}/{len(ad_ids)}: загружено {loaded}, снято с сайта {not_found}")
    print()


def load_sellers(connection: sqlite3.Connection, ads: list[sqlite3.Row], limit: int | None) -> None:
    print("## 2. Профили продавцов")
    known = {row["seller_id"] for row in connection.execute("SELECT seller_id FROM raw_sellers")}
    ad_sellers = {(json.loads(row["listing_json"]).get("user") or {}).get("id") for row in ads}
    without_profile = sorted(seller_id for seller_id in ad_sellers if seller_id is not None and seller_id not in known)
    seller_ids = without_profile[:limit]
    print(f"Продавцов без профиля: {len(without_profile)}; загружаем: {len(seller_ids)}")

    loaded = 0
    not_found = 0
    for number, seller_id in enumerate(seller_ids, start=1):
        try:
            profile_text: str | None = db.to_json_text(api.get_seller_profile(seller_id))
            loaded += 1
        except client.NotFoundError:
            profile_text = None
            not_found += 1
        connection.execute(
            "INSERT OR REPLACE INTO raw_sellers (seller_id, profile_json, fetched_at) VALUES (?, ?, ?)",
            (seller_id, profile_text, db.now_utc()),
        )
        if number % config.COMMIT_EVERY == 0 or number == len(seller_ids):
            connection.commit()
            print(f"    {number}/{len(seller_ids)}: загружено {loaded}, не найдено {not_found}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Сбор карточек объявлений и профилей продавцов")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    parser.add_argument("--limit", type=int, default=None, help="сколько карточек и профилей загрузить (для пробы)")
    parser.add_argument("--all-ads", action="store_true", help="все объявления рубрики, а не только последнего обхода")
    args = parser.parse_args()

    connection = db.connect()
    print(f"БД: {config.DB_PATH}\n")
    ads = db.select_rubric_ads(connection, args.rubric, args.all_ads)
    print()
    load_cards(connection, ads, args.limit)
    load_sellers(connection, ads, args.limit)
    print(f"Записано: {config.DB_PATH} (raw_ads.card_json, raw_sellers)")


if __name__ == "__main__":
    main()
