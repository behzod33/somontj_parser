"""ОТЧЁТ — сбор списка объявлений рубрики в БД (сырой слой).

Задача: забрать объявления рубрики из /api/items/ (все или по фильтрам) и справочники
(рубрика и её подрубрики, города, коды характеристик).
Если под запрос попадает больше 30 000 объявлений, он делится на диапазоны цен (лимит API).

Запуск из корня проекта:
    python -m scripts.crawl_listing                                         # фильтр filters/default.json
    python -m scripts.crawl_listing --filters-file filters/all_rubric_217.json  # вся рубрика 217
    python -m scripts.crawl_listing --price-max 4000                        # default.json, но цена до 4000
    python -m scripts.crawl_listing --no-filters-file --rubric 2845 --city 511  # 2-комнатные в Душанбе
    python -m scripts.crawl_listing --rooms-min 2 --rooms-max 3 --max-age-days 7  # 2–3 комнаты за неделю

Фильтры — в somontj/filters.py и filters/*.json. Объявления, которые не попали под фильтр, не трогаются.
Пометка «снято с сайта» (removed_at) ставится только при полном обходе рубрики без фильтров.

Пишет в data/somon.db:
    raw_ads          — объявления (новые добавляет, известные обновляет)
    raw_ad_changes   — что изменилось у известных объявлений (цена, текст, фото …)
    crawl_runs       — журнал обхода (с фильтрами)
    crawl_run_ads    — какие объявления найдены в этом обходе (по ним работают crawl_details и download_photos)
    dict_rubrics, dict_locations, dict_attr_codes, dict_attr_labels — справочники
"""

import argparse
import sqlite3
from collections import Counter
from typing import Any

from somontj import api, changes, clean, config, db, dictionaries, filters

# ---------- Справочники ----------


def save_rubric_and_children(connection: sqlite3.Connection, rubric_id: int) -> dict[str, Any]:
    """Рубрика обхода и её прямые подрубрики → dict_rubrics. Возвращает строку рубрики (с path).

    Полное дерево рубрик собирает scripts/build_rubrics.py; здесь — только то, что нужно для этой рубрики
    (например, названия подрубрик «1-комнатные», «2-комнатные» для аренды квартир).
    """
    page = api.get_rubric_page(rubric_id)
    rubric = page["rubric"]
    ancestors = rubric.get("ancestors") or []
    children = page.get("child_rubrics") or []
    now = db.now_utc()
    row = {
        "rubric_id": rubric["id"],
        "parent_id": ancestors[-1]["id"] if ancestors else None,
        "level": len(ancestors) + 1,
        "name": rubric["name"],
        "slug": rubric["slug"],
        "path": api.rubric_path(rubric),
        "adv_count": page.get("count"),
        "children_count": len(children),
        "fetched_at": now,
    }
    dictionaries.save_rubric(connection, row)
    child_rows = []
    for child in children:
        child_path = child["path"].strip("/")
        child_row = {
            "rubric_id": child["id"],
            "parent_id": row["rubric_id"],
            "level": row["level"] + 1,
            "name": child["name"],
            "slug": child_path.rsplit("/", 1)[-1],
            "path": child_path,
            "adv_count": child.get("count"),
            "children_count": None,  # подрубрику не открывали
            "fetched_at": now,
        }
        dictionaries.save_rubric(connection, child_row)
        child_rows.append(child_row)
    row["children"] = child_rows
    return row


def target_rubrics(rubric: dict[str, Any], local_filters: api.Filters) -> list[dict[str, Any]]:
    """Какие рубрики обходить: саму рубрику или её подрубрики «N-комнатные» из диапазона rooms_min…rooms_max."""
    has_rooms_filter = "rooms_min" in local_filters or "rooms_max" in local_filters
    if not has_rooms_filter:
        return [rubric]
    rooms_min = int(local_filters.get("rooms_min", 0))
    rooms_max = int(local_filters.get("rooms_max", 1000))
    with_rooms = [(child, clean.parse_rooms(child["name"])) for child in rubric["children"]]
    assert any(rooms is not None for _, rooms in with_rooms), (
        f"У рубрики {rubric['rubric_id']} «{rubric['name']}» нет подрубрик с числом комнат — фильтр rooms не применим"
    )
    targets = [child for child, rooms in with_rooms if rooms is not None and rooms_min <= rooms <= rooms_max]
    assert targets, f"Нет подрубрик с числом комнат от {rooms_min} до {rooms_max}"
    return targets


# ---------- Проверка фильтров ----------


def check_filters(
    connection: sqlite3.Connection,
    rubric_id: int,
    targets: list[dict[str, Any]],
    user_filters: api.Filters,
) -> None:
    """Проверяет фильтры до обхода и печатает, сколько объявлений под них попадает."""
    unknown = filters.check_filter_keys(connection, rubric_id, user_filters)
    assert not unknown, (
        f"Неизвестные фильтры {unknown}: сайт их молча проигнорирует и отдаст все объявления. "
        f"Допустимые: {sorted(filters.GENERAL_FILTER_KEYS | filters.LOCAL_FILTER_KEYS)} и характеристики рубрики "
        "(SELECT attr_key, label FROM dict_attr_labels WHERE rubric_id = ...), к числовым — суффиксы _min/_max."
    )
    api_filters, local_filters = filters.split_local(user_filters)
    total = api.count_items({"rubric": rubric_id})
    selected = sum(api.count_items({"rubric": target["rubric_id"], **api_filters}) for target in targets)
    print(f"Фильтры: {filters.describe(user_filters)}")
    if len(targets) > 1 or targets[0]["rubric_id"] != rubric_id:
        target_names = ", ".join(f"{target['rubric_id']} «{target['name']}»" for target in targets)
        print(f"Подрубрики по числу комнат: {target_names}")
    print(f"В рубрике всего: {total}; под фильтры сайта попадает: {selected}")
    if "max_age_days" in local_filters:
        days = local_filters["max_age_days"]
        print(f"Дополнительно после получения: только опубликованные или поднятые за {days} дн.")
    if user_filters and selected == total and "max_age_days" not in local_filters:
        print("ВНИМАНИЕ: с фильтрами столько же, сколько без них — проверьте, применяет ли сайт этот фильтр")
    else:
        print("OK: фильтры применяются")


def is_fresh_enough(item: dict[str, Any], oldest_allowed: str) -> bool:
    """Опубликовано или поднято не раньше oldest_allowed («ГГГГ-ММ-ДД ЧЧ:ММ:СС», UTC)."""
    last_activity = clean.latest_datetime(
        clean.parse_site_datetime(item.get("created_dt")),
        clean.parse_site_datetime(item.get("raise_dt")),
    )
    return last_activity is not None and last_activity >= oldest_allowed


# ---------- Деление запроса на части ----------


def split_into_queries(rubric_id: int, user_filters: api.Filters) -> list[api.Filters]:
    """Делит запрос на диапазоны цен так, чтобы в каждом было не больше MAX_RESULTS_PER_QUERY.

    Если цена задана фильтром, делится только этот диапазон.
    """
    base: api.Filters = {"rubric": rubric_id, **user_filters}
    total = api.count_items(base)
    if total <= config.MAX_RESULTS_PER_QUERY:
        return [base]

    ready: list[api.Filters] = []
    first_range = (int(user_filters.get("price_min", 0)), int(user_filters.get("price_max", config.PRICE_SEARCH_MAX)))
    ranges_to_check = [first_range]
    while ranges_to_check:
        price_min, price_max = ranges_to_check.pop()
        part: api.Filters = {**base, "price_min": price_min, "price_max": price_max}
        part_count = api.count_items(part)
        part_fits = part_count <= config.MAX_RESULTS_PER_QUERY
        if part_fits or price_min == price_max:
            if not part_fits:
                print(f"    ВНИМАНИЕ: цена {price_min}: {part_count} объявлений, будет взято только 30 000")
            if part_count > 0:
                ready.append(part)
            continue
        middle = (price_min + price_max) // 2
        ranges_to_check.append((price_min, middle))
        ranges_to_check.append((middle + 1, price_max))

    parts_total = sum(api.count_items(part) for part in ready)
    print(f"    частей по цене: {len(ready)}; объявлений в частях: {parts_total}, всего под запрос: {total}")
    if parts_total != total:
        print("    ВНИМАНИЕ: сумма частей не равна запросу — часть объявлений без цены или с дробной ценой")
    return ready


# ---------- Обход ----------


def save_listing_item(connection: sqlite3.Connection, item: dict[str, Any], rubric_id: int, now: str) -> list[str]:
    """Объявление из списка → raw_ads (новое добавляет, известное обновляет и снимает пометку «снято»).

    Перед обновлением сравнивает с прежней версией: изменения — в raw_ad_changes. Возвращает изменившиеся поля.
    """
    changed_fields = changes.record(connection, item["id"], item, now)
    connection.execute(
        """
        INSERT INTO raw_ads (ad_id, rubric_id, listing_json, listing_fetched_at, first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (ad_id) DO UPDATE SET
            rubric_id = excluded.rubric_id,
            listing_json = excluded.listing_json,
            listing_fetched_at = excluded.listing_fetched_at,
            last_seen_at = excluded.last_seen_at,
            removed_at = NULL
        """,
        (item["id"], rubric_id, db.to_json_text(item), now, now, now),
    )
    return changed_fields


def crawl(
    connection: sqlite3.Connection,
    rubric_id: int,
    targets: list[dict[str, Any]],
    user_filters: api.Filters,
    run_id: int,
) -> None:
    """Обходит все части запроса и пишет итог в crawl_runs. В БД сохраняются только объявления, прошедшие фильтры."""
    now = db.now_utc()
    api_filters, local_filters = filters.split_local(user_filters)
    oldest_allowed = None
    if "max_age_days" in local_filters:
        oldest_allowed = db.utc_days_ago(int(local_filters["max_age_days"]))
    all_before = {row["ad_id"] for row in connection.execute("SELECT ad_id FROM raw_ads")}
    active_rows = connection.execute(
        "SELECT ad_id FROM raw_ads WHERE rubric_id = ? AND removed_at IS NULL",
        (rubric_id,),
    )
    active_before = {row["ad_id"] for row in active_rows}

    seen: set[int] = set()
    received: set[int] = set()
    changed_fields: Counter[str] = Counter()
    changed_ads = 0
    rows_total = 0
    for target in targets:
        for part in split_into_queries(target["rubric_id"], api_filters):
            for page, data in api.iter_items_pages(part):
                for item in data["results"]:
                    received.add(item["id"])
                    if oldest_allowed is not None and not is_fresh_enough(item, oldest_allowed):
                        continue
                    item_changes = save_listing_item(connection, item, rubric_id, now)
                    if item_changes and item["id"] not in seen:
                        changed_ads += 1
                        changed_fields.update(item_changes)
                    connection.execute(
                        "INSERT OR IGNORE INTO crawl_run_ads (run_id, ad_id) VALUES (?, ?)",
                        (run_id, item["id"]),
                    )
                    seen.add(item["id"])
                rows_total += len(data["results"])
                connection.commit()
                print(f"    {filters.describe(part)} | стр. {page}: {len(data['results'])}, сохранено {len(seen)}")

    print(f"Строк получено: {rows_total}; дублей по id (сдвиг страниц во время обхода): {rows_total - len(received)}")
    if oldest_allowed is not None:
        print(
            f"Убрали старые: {len(received) - len(seen)} "
            f"(опубликованы и подняты раньше {oldest_allowed} UTC, фильтр max_age_days); осталось: {len(seen)}",
        )
    new_count = len(seen - all_before)
    print(f"Изменились с прошлого обхода: {changed_ads} объявлений; поля: {dict(changed_fields.most_common())}")

    is_full_crawl = not user_filters
    removed: set[int] = set()
    if is_full_crawl:
        removed = active_before - seen
        for ad_id in removed:
            connection.execute("UPDATE raw_ads SET removed_at = ? WHERE ad_id = ?", (now, ad_id))
    else:
        print("Обход с фильтрами: пометка «снято с сайта» не ставится (остальные объявления просто не запрашивались)")

    connection.execute(
        """
        UPDATE crawl_runs SET finished_at = ?, ads_seen = ?, ads_new = ?, ads_removed = ?, status = 'done'
        WHERE run_id = ?
        """,
        (db.now_utc(), len(seen), new_count, len(removed), run_id),
    )
    connection.commit()
    print(f"\nНайдено: {len(seen)}; новых в БД: {new_count}; снято с сайта с прошлого полного обхода: {len(removed)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Сбор списка объявлений рубрики")
    filters.add_filter_arguments(parser)
    args = parser.parse_args()
    rubric_id, user_filters, filters_source = filters.resolve(args)

    connection = db.connect()
    dictionaries.ensure_rubrics_table(connection)
    print(f"БД: {config.DB_PATH}")
    print(f"Фильтр: {filters_source}\n")

    print("## 1. Справочники")
    rubric = save_rubric_and_children(connection, rubric_id)
    print(f"Рубрика: {rubric['rubric_id']} {rubric['path']} «{rubric['name']}», подрубрик: {rubric['children_count']}")
    print(f"Городов: {dictionaries.save_locations(connection)}")
    codes_count = dictionaries.save_attr_codes(connection, rubric["rubric_id"], rubric["path"])
    print(f"Кодов характеристик: {codes_count}")
    connection.commit()

    print("\n## 2. Проверка фильтров")
    _, local_filters = filters.split_local(user_filters)
    targets = target_rubrics(rubric, local_filters)
    check_filters(connection, rubric_id, targets, user_filters)

    print("\n## 3. Обход списка")
    cursor = connection.execute(
        "INSERT INTO crawl_runs (rubric_id, filters, started_at, status) VALUES (?, ?, ?, 'running')",
        (rubric_id, db.to_json_text(user_filters), db.now_utc()),
    )
    run_id = int(cursor.lastrowid or 0)
    connection.commit()
    try:
        crawl(connection, rubric_id, targets, user_filters, run_id)
    except BaseException:
        connection.execute(
            "UPDATE crawl_runs SET status = 'failed', finished_at = ? WHERE run_id = ?",
            (db.now_utc(), run_id),
        )
        connection.commit()
        raise
    print(f"Записано: {config.DB_PATH} (raw_ads, crawl_runs №{run_id}, crawl_run_ads, dict_*)")


if __name__ == "__main__":
    main()
