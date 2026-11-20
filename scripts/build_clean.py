"""ОТЧЁТ — сборка чистого слоя БД из сырого.

Задача: из ответов сайта (raw_ads, raw_sellers) и справочников собрать очищенные таблицы.
Сеть не нужна: работает только с data/somon.db. Чистые таблицы каждый раз пересоздаются целиком,
поэтому правила очистки можно менять и пересобирать без повторного сбора.

Правила очистки — в somontj/clean.py. На каждом шаге печатается: было / что изменили или убрали и почему / осталось.

Запуск из корня проекта:
    python -m scripts.build_clean

Пишет в data/somon.db: ads, ad_attributes, sellers.
"""

import json
import sqlite3
from collections import Counter, defaultdict
from typing import Any

from somontj import clean, config, db, dictionaries, districts, enrich

FLOOR_KEY: str = config.WEB["floor_attr_key"]  # «Этаж» (коды сайта: 17 = цокольный, 170 = 17 этаж)


def recreate_clean_tables(connection: sqlite3.Connection) -> None:
    """Удаляет и заново создаёт таблицы чистого слоя (сырой слой и фото не трогает)."""
    for table in db.CLEAN_TABLES:
        connection.execute(f"DROP TABLE IF EXISTS {table}")
    connection.executescript(db.SCHEMA)


def load_raw_ads(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    """Сырые объявления: listing и card разобраны из JSON."""
    rows = connection.execute("SELECT * FROM raw_ads").fetchall()
    raw_ads: list[dict[str, Any]] = []
    for row in rows:
        raw_ads.append(
            {
                "ad_id": row["ad_id"],
                "rubric_id": row["rubric_id"],
                "listing": json.loads(row["listing_json"]),
                "card": json.loads(row["card_json"]) if row["card_json"] else None,
                "first_seen_at": row["first_seen_at"],
                "last_seen_at": row["last_seen_at"],
                "removed_at": row["removed_at"],
            },
        )
    return raw_ads


def subrubric_names(raw_ads: list[dict[str, Any]], connection: sqlite3.Connection) -> dict[int, str]:
    """Названия подрубрик: из справочника рубрик и из breadcrumbs загруженных карточек."""
    names = {row["rubric_id"]: row["name"] for row in connection.execute("SELECT rubric_id, name FROM dict_rubrics")}
    for raw in raw_ads:
        card = raw["card"]
        if card:
            for crumb in card.get("breadcrumbs") or []:
                names[crumb["id"]] = crumb["name"]
    return names


# ---------- 1. Объявления ----------


def load_phones(connection: sqlite3.Connection) -> tuple[dict[int, str], dict[int, str]]:
    """Телефоны из raw_phones: (по объявлению, по продавцу). У продавца — телефон из последнего ответа."""
    by_ad: dict[int, str] = {}
    by_seller: dict[int, str] = {}
    rows = connection.execute(
        "SELECT ad_id, seller_id, phone_json FROM raw_phones WHERE phone_json IS NOT NULL ORDER BY fetched_at",
    )
    for row in rows:
        phone = clean.normalize_phone(json.loads(row["phone_json"]).get("phone"))
        if phone is None:
            continue
        by_ad[row["ad_id"]] = phone
        if row["seller_id"] is not None:
            by_seller[row["seller_id"]] = phone
    return by_ad, by_seller


def count_sellers_per_point(raw_ads: list[dict[str, Any]]) -> dict[tuple[float, float], int]:
    """Сколько разных авторов у каждой точки координат — по всем объявлениям в БД."""
    sellers: dict[tuple[float, float], set[int]] = defaultdict(set)
    for raw in raw_ads:
        source = raw["card"] or raw["listing"]
        coordinates = source.get("coordinates") or {}
        seller_id = (source.get("user") or {}).get("id")
        has_point = coordinates.get("latitude") is not None and coordinates.get("longitude") is not None
        if has_point and seller_id is not None:
            sellers[clean.point_key(coordinates["latitude"], coordinates["longitude"])].add(seller_id)
    return {point: len(point_sellers) for point, point_sellers in sellers.items()}


def build_ad_row(
    raw: dict[str, Any],
    rubric_names: dict[int, str],
    cities: dict[int, sqlite3.Row],
    photos_downloaded: dict[int, int],
    phones_by_ad: dict[int, str],
    district_rules: dict[int, dict[str, Any]],
    sellers_per_point: dict[tuple[float, float], int],
) -> dict[str, Any]:
    """Одна строка таблицы ads. Поля, которые есть и в карточке, и в списке, берутся из карточки (она свежее)."""
    listing = raw["listing"]
    card = raw["card"] or {}
    source = card or listing
    ad_id = raw["ad_id"]

    city_id = source.get("city")
    city = cities.get(city_id) if city_id is not None else None
    coordinates = source.get("coordinates") or {}
    latitude = coordinates.get("latitude")
    longitude = coordinates.get("longitude")
    city_center = None
    if city is not None and city["latitude"] is not None:
        city_center = (city["latitude"], city["longitude"])
    shared_sellers = 0
    if latitude is not None and longitude is not None:
        shared_sellers = sellers_per_point.get(clean.point_key(latitude, longitude), 0)
    coords_status = clean.coords_status(latitude, longitude, city_center, shared_sellers)
    # Заглушка (центр города или общая точка сайта) — это не адрес, а пустое значение: в чистом слое NULL.
    # Исходная точка остаётся в raw_ads, причина — в coords_status.
    coords_is_placeholder = coords_status in (clean.COORDS_CITY_CENTER, clean.COORDS_SHARED_POINT)
    clean_latitude = None if coords_is_placeholder else latitude
    clean_longitude = None if coords_is_placeholder else longitude

    attrs = source.get("attrs") or {}
    district_raw = attrs.get("attrs__district")
    district = clean.normalize_district(district_raw)
    title = clean.clean_text(source.get("title"))
    description = clean.clean_text(source.get("description"))
    district_admin, district_admin_source = districts.resolve(
        district_rules,
        city_id,
        district,
        f"{title or ''} {description or ''}",
    )
    subrubric_id = listing.get("rubric")
    subrubric_name = rubric_names.get(subrubric_id) if subrubric_id is not None else None
    created_at = clean.parse_site_datetime(source.get("created_dt"))
    raised_at = clean.parse_site_datetime(source.get("raise_dt"))
    downloaded = photos_downloaded.get(ad_id, 0)

    return {
        "ad_id": ad_id,
        "url": f"{config.SITE_URL}/adv/{ad_id}_{listing['slug']}/",
        "rubric_id": raw["rubric_id"],
        "subrubric_id": subrubric_id,
        "subrubric_name": subrubric_name,
        "rooms": clean.parse_rooms(subrubric_name),
        "title": title,
        "description": description,
        "price": clean.parse_price(source.get("price")),
        "currency": clean.clean_text(source.get("currency")),
        "price_description": clean.clean_text(source.get("price_description")),
        "negotiable_price": clean.to_flag(source.get("negotiable_price")),
        "exchange": clean.to_flag(source.get("exchange")),
        "square_meter_price": clean.clean_text(card.get("square_meter_price")),
        "city_id": city_id,
        "city_name": city["name"] if city is not None else None,
        "district_raw": district_raw,
        "district": district,
        "district_admin": district_admin,
        "district_admin_source": district_admin_source,
        "latitude": clean_latitude,
        "longitude": clean_longitude,
        "coords_status": coords_status,
        "coords_is_exact": None if coords_status is None else clean.to_flag(coords_status == clean.COORDS_EXACT),
        "coords_shared_sellers": shared_sellers if coords_status is not None else None,
        "created_at": created_at,
        "raised_at": raised_at,
        "last_activity_at": clean.latest_datetime(created_at, raised_at),
        "hit_count": source.get("hit_count"),
        "phone_hit_count": source.get("phone_hitcount"),
        "seller_id": (source.get("user") or {}).get("id"),
        "phone": phones_by_ad.get(ad_id),
        "whatsapp": clean.clean_text(card.get("whatsapp")),
        "viber": clean.clean_text(card.get("viber")),
        "video_link": clean.clean_text(source.get("video_link")),
        "is_top": clean.to_flag(source.get("in_top")),
        "is_premium": clean.to_flag(source.get("in_premium")),
        "is_vip_plus": clean.to_flag(source.get("in_vip_plus")),
        "photos_count": len(source.get("images") or []),
        "photos_downloaded": downloaded,
        "photos_dir": f"data/photos/{ad_id}" if downloaded > 0 else None,
        "has_card": 1 if raw["card"] else 0,
        "first_seen_at": raw["first_seen_at"],
        "last_seen_at": raw["last_seen_at"],
        "removed_at": raw["removed_at"],
    }


def insert_rows(connection: sqlite3.Connection, table: str, rows: list[dict[str, Any]]) -> None:
    """Вставляет список словарей в таблицу (имена ключей = имена колонок)."""
    if not rows:
        return
    columns = list(rows[0])
    placeholders = ", ".join("?" for _ in columns)
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})"
    connection.executemany(sql, [tuple(row[column] for column in columns) for row in rows])


def print_district_admin_stats(rows: list[dict[str, Any]], district_rules: dict[int, dict[str, Any]]) -> None:
    """Административный район по справочнику: сколько определено и откуда, по городам из справочника."""
    for city_id in district_rules:
        city_rows = [row for row in rows if row["city_id"] == city_id]
        if not city_rows:
            continue
        sources = Counter(row["district_admin_source"] or "не определён" for row in city_rows)
        by_district = Counter(row["district_admin"] for row in city_rows if row["district_admin"])
        resolved = sum(by_district.values())
        print(f"    административный район, город {city_id}: определён {resolved} из {len(city_rows)} "
              f"({resolved / len(city_rows):.0%})")
        print(f"        откуда: {dict(sources.most_common())}")
        print(f"        по районам: {dict(by_district.most_common())}")
        unresolved = Counter(row["district"] for row in city_rows if row["district_admin_source"] is None)
        print(f"        не определён, частые ориентиры: {unresolved.most_common(8)}")


def add_numbers_and_quality(
    connection: sqlite3.Connection,
    rows: list[dict[str, Any]],
    raw_ads: list[dict[str, Any]],
) -> None:
    """Площадь, этаж, цена за м² числами, проверка правдоподобности, текст для моделей; печатает итог."""
    floor_codes: dict[tuple[int, str], str] = {}
    code_rows = connection.execute(
        "SELECT rubric_id, code, text FROM dict_attr_codes WHERE attr_key = ?",
        (FLOOR_KEY,),
    )
    for code_row in code_rows:
        floor_codes[(code_row["rubric_id"], code_row["code"])] = code_row["text"]
    raw_by_id = {raw["ad_id"]: raw for raw in raw_ads}

    issues_counter: Counter[str] = Counter()
    for row in rows:
        raw = raw_by_id[row["ad_id"]]
        attrs = (raw["card"] or raw["listing"]).get("attrs") or {}
        rubric_floor_codes = {code: text for (rubric, code), text in floor_codes.items() if rubric == row["rubric_id"]}
        row["floor"] = clean.parse_floor(attrs.get(FLOOR_KEY), rubric_floor_codes)
        area_raw = clean.parse_area(attrs.get(config.WEB["area_attr_key"]))
        area_ok, price_per_m2, issues = enrich.check_area_and_price(area_raw, row["rooms"], row["price"])
        row["area_m2"] = area_ok
        row["price_per_m2"] = price_per_m2
        row["quality_issues"] = "; ".join(text for _, text in issues) or None
        issues_counter.update(kind for kind, _ in issues)
        row["description_plain"] = clean.plain_text(row["description"])
        row["description_has_tajik"] = clean.has_tajik_letters(row["description"])

    basement = sum(1 for row in rows if row["floor"] == 0)
    print(f"    этаж числом: цокольный (код сайта 17) — {basement}; код 170 → 17 этаж")
    flagged = sum(1 for row in rows if row["quality_issues"])
    print(f"    подозрительные значения (quality_issues, строки не удаляются): {flagged}")
    print(f"        по видам: {dict(issues_counter)}")
    no_area = sum(1 for row in rows if row["area_m2"] is None)
    print(f"    площадь в area_m2: убрали неправдоподобную или пустую у {no_area}, осталось {len(rows) - no_area}")
    print(f"    описание с таджикскими буквами: {sum(1 for row in rows if row['description_has_tajik'])}")


def add_history_and_duplicates(connection: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Добавляет в строки ads историю цены (raw_ad_changes) и группы дублей (описание, фото); печатает итог."""
    history = enrich.price_history(connection)
    for row in rows:
        info = history.get(row["ad_id"], {})
        price_first = info.get("price_first") or row["price"]  # нет изменений цены — первая цена = текущая
        row["price_first"] = price_first
        row["price_change_pct"] = enrich.price_change_pct(price_first, row["price"])
        row["price_changes"] = info.get("price_changes", 0)
        row["price_changed_at"] = info.get("price_changed_at")
        row["changes_count"] = info.get("changes_count", 0)

    photo_md5_by_ad: dict[int, set[str]] = defaultdict(set)
    for photo in connection.execute("SELECT ad_id, file_md5 FROM photos WHERE file_md5 IS NOT NULL"):
        photo_md5_by_ad[photo["ad_id"]].add(photo["file_md5"])
    hashes_by_ad: dict[int, list[str]] = defaultdict(list)
    for photo in connection.execute("SELECT ad_id, dhash FROM photo_hashes"):
        hashes_by_ad[photo["ad_id"]].append(photo["dhash"])
    photo_links, generic_photos = enrich.similar_photo_links(rows, hashes_by_ad)
    groups = enrich.duplicate_groups(rows, photo_md5_by_ad, photo_links)
    for row in rows:
        group = groups.get(row["ad_id"])
        row["duplicate_group"] = group["group"] if group else None
        row["duplicate_count"] = group["count"] if group else None
        row["duplicate_sellers"] = group["sellers"] if group else None
        row["duplicate_reason"] = group["reason"] if group else None

    changed = sum(1 for row in rows if row["changes_count"])
    price_down = sum(1 for row in rows if (row["price_change_pct"] or 0) < 0)
    price_up = sum(1 for row in rows if (row["price_change_pct"] or 0) > 0)
    print(f"    изменились между обходами: {changed}; цена снижена: {price_down}, повышена: {price_up}")
    print_duplicate_stats(rows, hashes_by_ad, photo_links, generic_photos)


def print_duplicate_stats(
    rows: list[dict[str, Any]],
    hashes_by_ad: dict[int, list[str]],
    photo_links: set[tuple[int, int]],
    generic_photos: int,
) -> None:
    """Итог группировки «одна квартира в разных объявлениях»."""
    ads_with_hashes = sum(1 for row in rows if row["ad_id"] in hashes_by_ad)
    print(
        f"    отпечатки фото: у {ads_with_hashes} из {len(rows)} объявлений (scripts.photo_hashes); "
        f"пар с похожими фото: {len(photo_links)}; общих фото (логотип, фасад) не учтено: {generic_photos}",
    )
    group_ids = {row["duplicate_group"] for row in rows if row["duplicate_group"]}
    cross_seller = {row["duplicate_group"] for row in rows if (row["duplicate_sellers"] or 0) > 1}
    grouped_ads = sum(1 for row in rows if row["duplicate_group"])
    print(
        f"    одна квартира в разных объявлениях: групп {len(group_ids)}, объявлений {grouped_ads}; "
        f"групп с разными авторами: {len(cross_seller)}",
    )
    reasons = Counter(row["duplicate_reason"] for row in rows if row["duplicate_group"] == row["ad_id"])
    print(f"    чем связаны группы: {dict(reasons.most_common())}")
    sizes = Counter(row["duplicate_count"] for row in rows if row["duplicate_group"] == row["ad_id"])
    print(f"    размер групп (объявлений: групп): {dict(sorted(sizes.items()))}")


def step_1_ads(connection: sqlite3.Connection, raw_ads: list[dict[str, Any]]) -> None:
    print("## 1. Объявления → ads")
    cities = {row["city_id"]: row for row in connection.execute("SELECT * FROM dict_locations")}
    photos_downloaded = {
        row["ad_id"]: row["photos"]
        for row in connection.execute("SELECT ad_id, COUNT(*) AS photos FROM photos GROUP BY ad_id")
    }
    rubric_names = subrubric_names(raw_ads, connection)
    phones_by_ad, _ = load_phones(connection)
    district_rules = districts.load_rules()
    sellers_per_point = count_sellers_per_point(raw_ads)
    rows = [
        build_ad_row(raw, rubric_names, cities, photos_downloaded, phones_by_ad, district_rules, sellers_per_point)
        for raw in raw_ads
    ]
    add_numbers_and_quality(connection, rows, raw_ads)
    add_history_and_duplicates(connection, rows)
    insert_rows(connection, "ads", rows)

    total = len(rows)
    print(f"Было в сыром слое: {total}. Строки не удаляются, снятые с сайта остаются с пометкой removed_at.")
    print(f"    снято с сайта (removed_at): {sum(1 for row in rows if row['removed_at'])}")
    print(f"    с подробной карточкой: {sum(row['has_card'] for row in rows)}")

    raw_prices = [raw["listing"].get("price") for raw in raw_ads]
    price_missing = sum(1 for row in rows if row["price"] is None)
    print(f"    цена → число; пустая/не число/<= 0 → NULL: {price_missing} (было пустых: {raw_prices.count(None)})")
    print(f"    дата создания не разобрана: {sum(1 for row in rows if row['created_at'] is None)}")
    print(f"    описание пустое после очистки: {sum(1 for row in rows if row['description'] is None)}")

    districts_raw = {row["district_raw"] for row in rows if row["district_raw"]}
    districts_clean = {row["district"] for row in rows if row["district"]}
    print(f"    район: разных написаний {len(districts_raw)} → после очистки {len(districts_clean)}")
    print_district_admin_stats(rows, district_rules)
    coords_counts = Counter(row["coords_status"] or "нет координат" for row in rows)
    print(
        f"    координаты (coords_status): {dict(coords_counts.most_common())}; заглушка — центр своего города "
        f"или та же точка у ≥ {config.SHARED_POINT_MIN_SELLERS} разных авторов; у заглушек latitude/longitude = NULL",
    )
    print(f"    без подрубрики (числа комнат): {sum(1 for row in rows if row['subrubric_name'] is None)}")
    print(f"    число комнат из названия подрубрики не извлечено: {sum(1 for row in rows if row['rooms'] is None)}")
    activity = [row["last_activity_at"] for row in rows if row["last_activity_at"]]
    if activity:
        print(f"    последняя активность (публикация/поднятие), UTC: от {min(activity)} до {max(activity)}")
    print(f"    с телефоном объявления: {sum(1 for row in rows if row['phone'])}")
    print(f"Осталось: {total}\n")


# ---------- 2. Характеристики ----------


def step_2_attributes(connection: sqlite3.Connection, raw_ads: list[dict[str, Any]]) -> None:
    print("## 2. Характеристики → ad_attributes")
    labels = {
        (row["rubric_id"], row["attr_key"]): row["label"]
        for row in connection.execute("SELECT * FROM dict_attr_labels")
    }
    codes: dict[tuple[int, str], dict[str, str]] = defaultdict(dict)
    range_attrs: set[tuple[int, str]] = set()  # числовые поля, где коды — только отдельные значения (этаж 17, 170)
    for row in connection.execute("SELECT * FROM dict_attr_codes"):
        codes[(row["rubric_id"], row["attr_key"])][row["code"]] = row["text"]
        if row["source"] == dictionaries.RANGE_CODE_SOURCE:
            range_attrs.add((row["rubric_id"], row["attr_key"]))

    rows: list[dict[str, Any]] = []
    empty_skipped = 0
    undecoded: dict[str, set[str]] = defaultdict(set)
    for raw in raw_ads:
        source = raw["card"] or raw["listing"]
        for attr_key, value in (source.get("attrs") or {}).items():
            if value in (None, ""):
                empty_skipped += 1
                continue
            value_raw = str(value)
            attr_codes = codes.get((raw["rubric_id"], attr_key))
            if attr_codes is None:
                value_text: str | None = clean.clean_text(value_raw)  # число или свободный текст
            elif (raw["rubric_id"], attr_key) in range_attrs:
                value_text = attr_codes.get(value_raw, value_raw)  # код (17 → «Цокольный») или обычное число
            else:
                value_text = attr_codes.get(value_raw)
                if value_text is None:
                    undecoded[attr_key].add(value_raw)
            rows.append(
                {
                    "ad_id": raw["ad_id"],
                    "attr_key": attr_key,
                    "attr_label": labels.get((raw["rubric_id"], attr_key)),
                    "value_raw": value_raw,
                    "value_text": value_text,
                },
            )
    insert_rows(connection, "ad_attributes", rows)

    print(f"Было значений: {len(rows) + empty_skipped}")
    print(f"Убрали пустые (характеристика не указана автором): {empty_skipped}")
    print(f"Осталось: {len(rows)}")
    if undecoded:
        print("Коды без расшифровки (value_text = NULL):", {key: sorted(values) for key, values in undecoded.items()})
    else:
        print("OK: все коды расшифрованы")
    print()


# ---------- 3. Продавцы ----------


def step_3_sellers(connection: sqlite3.Connection, raw_ads: list[dict[str, Any]]) -> None:
    print("## 3. Продавцы → sellers")
    profiles = {
        row["seller_id"]: json.loads(row["profile_json"]) if row["profile_json"] else None
        for row in connection.execute("SELECT seller_id, profile_json FROM raw_sellers")
    }
    _, phones_by_seller = load_phones(connection)

    # Данные продавца из объявлений: берём самое свежее объявление, данные карточки поверх данных списка
    latest_ads = sorted(raw_ads, key=lambda raw: raw["last_seen_at"])
    sellers: dict[int, dict[str, Any]] = {}
    for raw in latest_ads:
        user = dict(raw["listing"].get("user") or {})
        if raw["card"]:
            user.update(raw["card"].get("user") or {})
        if user.get("id") is None:
            continue
        user["ads_count"] = raw["listing"].get("owner_advert_count")
        sellers[user["id"]] = user

    rows: list[dict[str, Any]] = []
    for seller_id, user in sellers.items():
        profile = profiles.get(seller_id) or {}
        rating = profile.get("seller_rating") or {}
        rows.append(
            {
                "seller_id": seller_id,
                "name": clean.clean_text(profile.get("name") or user.get("name")),
                "company_name": clean.clean_text(profile.get("company_name") or user.get("company_name")),
                "legal_name": clean.clean_text(user.get("legal_name")),
                "account_type": clean.clean_text(user.get("account_type")),
                "is_business": clean.to_flag(profile.get("is_business")),
                "is_company": clean.to_flag(profile.get("is_company")),
                "verified": clean.to_flag(user.get("verified")),
                "has_email": clean.to_flag(user.get("has_email")),
                "joined": clean.clean_text(user.get("joined")),
                "posting_since": clean.clean_text(profile.get("posting_since")),
                "posting_year": profile.get("posting_year"),
                "address": clean.clean_text(profile.get("address")),
                "website": clean.clean_text(profile.get("website") or user.get("website")),
                "working_hours": clean.clean_text(json.dumps(profile["working_hours"], ensure_ascii=False))
                if profile.get("working_hours")
                else None,
                "about": clean.clean_text(profile.get("about")),
                "rating_average": rating.get("average_rating"),
                "reviews_count": rating.get("reviews_count"),
                "phone": phones_by_seller.get(seller_id) or clean.normalize_phone(user.get("phone")),
                "contact_phone": clean.clean_text(profile.get("contact_phone") or user.get("contact_phone")),
                "ads_count": user.get("ads_count"),
                "has_profile": 1 if profiles.get(seller_id) else 0,
            },
        )

    # Агент или собственник — по признакам (settings.json, seller_kind)
    texts_by_seller: dict[int, list[str]] = defaultdict(list)
    for raw in raw_ads:
        source = raw["card"] or raw["listing"]
        seller_id = (source.get("user") or {}).get("id")
        texts_by_seller[seller_id].append(f"{source.get('title') or ''} {source.get('description') or ''}")
    for row in rows:
        kind, reason = enrich.seller_kind(row, texts_by_seller.get(row["seller_id"], []))
        row["seller_kind"] = kind
        row["seller_kind_reason"] = reason
    insert_rows(connection, "sellers", rows)

    print(f"Продавцов (уникальных по id): {len(rows)}")
    print(f"    с загруженным профилем: {sum(row['has_profile'] for row in rows)}")
    print(f"    с телефоном: {sum(1 for row in rows if row['phone'])} (телефоны собирает crawl_contacts с сессией)")
    print(f"    с контактным телефоном компании: {sum(1 for row in rows if row['contact_phone'])}")
    print(f"    с отзывами: {sum(1 for row in rows if row['reviews_count'])}")
    kinds = Counter(row["seller_kind"] for row in rows)
    print(f"    агент или собственник (по признакам, это оценка): {dict(kinds.most_common())}\n")


# ---------- 4. Отзывы ----------


def step_4_reviews(connection: sqlite3.Connection) -> None:
    print("## 4. Отзывы → seller_reviews")
    rows: list[dict[str, Any]] = []
    duplicates = 0
    seen_ids: set[int] = set()
    for raw in connection.execute("SELECT seller_id, reviews_json FROM raw_reviews"):
        for review in json.loads(raw["reviews_json"])["results"]:
            if review["id"] in seen_ids:
                duplicates += 1
                continue
            seen_ids.add(review["id"])
            advert = review.get("advert") or {}
            reasons = [clean.clean_text(reason) for reason in review.get("reasons") or []]
            reply = review.get("seller_reply")
            reply_text = reply.get("text") if isinstance(reply, dict) else reply
            rows.append(
                {
                    "review_id": review["id"],
                    "seller_id": raw["seller_id"],
                    "author_name": clean.clean_text(review.get("author_name")),
                    "created_at": clean.parse_dotted_date(review.get("created_at")),
                    "rating": review.get("rating"),
                    "deal_status": clean.clean_text(review.get("deal_status")),
                    "advert_id": advert.get("id"),
                    "advert_title": clean.clean_text(advert.get("title")),
                    "reasons": "; ".join(reason for reason in reasons if reason) or None,
                    "comment": clean.clean_text(review.get("comment")),
                    "seller_reply": clean.clean_text(reply_text),
                },
            )
    insert_rows(connection, "seller_reviews", rows)
    print(f"Отзывов: {len(rows) + duplicates}; убрали дублей по id: {duplicates}; осталось: {len(rows)}\n")


# ---------- 5. Проверки ----------


def step_5_checks(connection: sqlite3.Connection) -> None:
    print("## 5. Проверки")
    negative_prices = connection.execute("SELECT COUNT(*) FROM ads WHERE price <= 0").fetchone()[0]
    assert negative_prices == 0, f"Есть цены <= 0: {negative_prices}"
    print("OK: все цены > 0 или NULL")

    sellers_missing = connection.execute(
        "SELECT COUNT(*) FROM ads WHERE seller_id IS NOT NULL AND seller_id NOT IN (SELECT seller_id FROM sellers)",
    ).fetchone()[0]
    assert sellers_missing == 0, f"Объявлений с продавцом, которого нет в sellers: {sellers_missing}"
    print("OK: у каждого объявления продавец есть в sellers")

    placeholders_with_point = connection.execute(
        "SELECT COUNT(*) FROM ads WHERE coords_is_exact = 0 AND (latitude IS NOT NULL OR longitude IS NOT NULL)",
    ).fetchone()[0]
    assert placeholders_with_point == 0, f"У заглушек остались координаты: {placeholders_with_point}"
    print("OK: у заглушек координаты пустые (NULL), причина — в coords_status")

    photo_paths = [row["file_path"] for row in connection.execute("SELECT file_path FROM photos")]
    files_missing = [path for path in photo_paths if not (config.PROJECT_DIR / path).exists()]
    assert not files_missing, f"Фото есть в БД, но нет на диске: {len(files_missing)}, например {files_missing[:3]}"
    print(f"OK: все {len(photo_paths)} фото из таблицы photos лежат на диске")


def main() -> None:
    connection = db.connect()
    print(f"БД: {config.DB_PATH}\n")
    recreate_clean_tables(connection)
    raw_ads = load_raw_ads(connection)
    step_1_ads(connection, raw_ads)
    step_2_attributes(connection, raw_ads)
    step_3_sellers(connection, raw_ads)
    step_4_reviews(connection)
    connection.commit()
    step_5_checks(connection)
    print(f"\nЗаписано: {config.DB_PATH} (ads, ad_attributes, sellers, seller_reviews)")


if __name__ == "__main__":
    main()
