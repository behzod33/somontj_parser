"""ОТЧЁТ — сбор контактов и отзывов авторов в БД (сырой слой).

Задача:
    1. Телефоны: /api/items/get_phone/<id объявления>/. Нужна сессия аккаунта (scripts/login.py).
       Сайт учитывает каждый показ телефона, поэтому:
         - по умолчанию один запрос на продавца (телефон берётся по одному его объявлению);
           --per-ad — телефон каждого объявления (у агентств телефоны в объявлениях могут различаться);
         - не больше PHONE_LIMIT_PER_RUN (50) показов за запуск, --limit меняет;
         - если сайт ответил 401/403 — сбор сразу останавливается (сессия устарела или лимит).
    2. Отзывы о продавцах: /api/v2/spa/users/<id>/reviews/, все страницы. Вход не нужен.
       Загружаются только у продавцов, у которых по профилю есть отзывы (профили — из crawl_details).

Какие объявления: по умолчанию — последнего обхода crawl_listing рубрики; --all-ads — все в БД.
Берёт только то, чего ещё нет в БД, поэтому скрипт можно запускать повторно.

Запуск из корня проекта (после crawl_details):
    python -m scripts.crawl_contacts                 # до 50 телефонов + отзывы
    python -m scripts.crawl_contacts --limit 5       # проба
    python -m scripts.crawl_contacts --skip-phones   # только отзывы (без входа в аккаунт)

Пишет в data/somon.db: raw_phones, raw_reviews.
"""

import argparse
import json
import sqlite3
from typing import Any

from somontj import api, client, config, db, session


def seller_of(row: sqlite3.Row) -> int | None:
    """Продавец объявления из сохранённого списка."""
    return (json.loads(row["listing_json"]).get("user") or {}).get("id")


# ---------- 1. Телефоны ----------


def phone_candidates(connection: sqlite3.Connection, ads: list[sqlite3.Row], per_ad: bool) -> list[tuple[int, int]]:
    """Объявления, по которым нужно запросить телефон: (ad_id, seller_id)."""
    fetched_ads = {row["ad_id"] for row in connection.execute("SELECT ad_id FROM raw_phones")}
    sellers_with_phone = {
        row["seller_id"]
        for row in connection.execute("SELECT seller_id FROM raw_phones WHERE phone_json IS NOT NULL")
    }
    candidates: list[tuple[int, int]] = []
    planned_sellers: set[int] = set()
    for row in ads:
        ad_id = row["ad_id"]
        seller_id = seller_of(row)
        if ad_id in fetched_ads or seller_id is None:
            continue
        if not per_ad:
            already_known = seller_id in sellers_with_phone or seller_id in planned_sellers
            if already_known:
                continue
            planned_sellers.add(seller_id)
        candidates.append((ad_id, seller_id))
    return candidates


def load_phones(connection: sqlite3.Connection, ads: list[sqlite3.Row], limit: int, per_ad: bool) -> None:
    print("## 1. Телефоны")
    cookie = session.load_cookie()
    session.check_cookie(cookie)
    print("OK: сессия аккаунта действует")

    candidates = phone_candidates(connection, ads, per_ad)
    to_fetch = candidates[:limit]
    mode = "каждого объявления" if per_ad else "по одному на продавца"
    print(f"Режим: {mode}. Нужно запросить: {len(candidates)}; в этом запуске (лимит {limit}): {len(to_fetch)}")

    loaded = 0
    empty = 0
    not_found = 0
    for number, (ad_id, seller_id) in enumerate(to_fetch, start=1):
        try:
            response = api.get_phone(ad_id, cookie)
        except client.NotFoundError:
            connection.execute(
                "INSERT OR REPLACE INTO raw_phones (ad_id, seller_id, phone_json, fetched_at) VALUES (?, ?, NULL, ?)",
                (ad_id, seller_id, db.now_utc()),
            )
            not_found += 1
            continue
        except client.AuthRequiredError as error:
            connection.commit()
            print(f"СТОП: сайт отказал в показе телефона ({error}).")
            print("Возможные причины: сессия устарела (запустите scripts.login) или достигнут лимит показов.")
            break
        connection.execute(
            "INSERT OR REPLACE INTO raw_phones (ad_id, seller_id, phone_json, fetched_at) VALUES (?, ?, ?, ?)",
            (ad_id, seller_id, db.to_json_text(response), db.now_utc()),
        )
        if response.get("phone"):
            loaded += 1
        else:
            empty += 1
        if number % 10 == 0 or number == len(to_fetch):
            connection.commit()
            progress = f"телефон получен {loaded}, пустой {empty}, объявление снято {not_found}"
            print(f"    {number}/{len(to_fetch)}: {progress}")
    connection.commit()
    print()


# ---------- 2. Отзывы ----------


def next_page_url(seller_id: int, next_page: Any) -> str:
    """Адрес следующей страницы отзывов по значению next_page из ответа.

    НЕ ПРОВЕРЕНО: у проверенных продавцов next_page был пустым (все отзывы на одной странице).
    Поддержаны варианты: полный адрес, путь от корня сайта, номер страницы.
    """
    text = str(next_page)
    if text.startswith("http"):
        return text
    if text.startswith("/"):
        return config.SITE_URL + text
    return f"{config.API_URL}/v2/spa/users/{seller_id}/reviews/?page={text}"


def load_reviews(connection: sqlite3.Connection, ads: list[sqlite3.Row]) -> None:
    print("## 2. Отзывы о продавцах")
    ad_sellers = {seller_id for seller_id in (seller_of(row) for row in ads) if seller_id is not None}
    profiles = {
        row["seller_id"]: json.loads(row["profile_json"])
        for row in connection.execute("SELECT seller_id, profile_json FROM raw_sellers WHERE profile_json IS NOT NULL")
    }
    loaded_before = {row["seller_id"] for row in connection.execute("SELECT seller_id FROM raw_reviews")}

    without_profile = [seller_id for seller_id in ad_sellers if seller_id not in profiles]
    with_reviews = [
        seller_id
        for seller_id in ad_sellers
        if seller_id in profiles and ((profiles[seller_id].get("seller_rating") or {}).get("reviews_count") or 0) > 0
    ]
    to_fetch = [seller_id for seller_id in with_reviews if seller_id not in loaded_before]
    print(f"Продавцов в выборке: {len(ad_sellers)}; без профиля (сначала crawl_details): {len(without_profile)}")
    print(f"С отзывами по профилю: {len(with_reviews)}; уже загружено: {len(with_reviews) - len(to_fetch)}")

    reviews_total = 0
    for seller_id in to_fetch:
        data = api.get_seller_reviews(seller_id)
        header = data.get("header")
        results = list(data["reviews"]["results"])
        next_page = data["reviews"].get("next_page")
        pages = 1
        # Предел страниц — защита от бесконечного цикла, если сайт будет отдавать next_page по кругу
        while next_page and pages < config.MAX_REVIEW_PAGES:
            data = api.get_seller_reviews(seller_id, next_page_url(seller_id, next_page))
            results.extend(data["reviews"]["results"])
            next_page = data["reviews"].get("next_page")
            pages += 1
        connection.execute(
            "INSERT OR REPLACE INTO raw_reviews (seller_id, reviews_json, fetched_at) VALUES (?, ?, ?)",
            (seller_id, db.to_json_text({"header": header, "results": results}), db.now_utc()),
        )
        reviews_total += len(results)
    connection.commit()
    print(f"Загружено продавцов: {len(to_fetch)}, отзывов: {reviews_total}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Телефоны и отзывы авторов")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    parser.add_argument("--limit", type=int, default=config.PHONE_LIMIT_PER_RUN, help="сколько телефонов за запуск")
    parser.add_argument("--per-ad", action="store_true", help="телефон каждого объявления, а не одного на продавца")
    parser.add_argument("--skip-phones", action="store_true", help="не запрашивать телефоны (без входа в аккаунт)")
    parser.add_argument("--all-ads", action="store_true", help="все объявления рубрики, а не только последнего обхода")
    args = parser.parse_args()

    connection = db.connect()
    print(f"БД: {config.DB_PATH}\n")
    ads = db.select_rubric_ads(connection, args.rubric, args.all_ads)
    print()
    if not args.skip_phones:
        load_phones(connection, ads, args.limit, args.per_ad)
    load_reviews(connection, ads)
    print(f"Записано: {config.DB_PATH} (raw_phones, raw_reviews)")


if __name__ == "__main__":
    main()
