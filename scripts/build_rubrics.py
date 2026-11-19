"""ОТЧЁТ — справочник рубрик: всё дерево рубрик сайта с id, названиями, путями и числом объявлений.

Задача: собрать все рубрики любой глубины (Недвижимость → Аренда квартир → 1-комнатные;
Транспорт → Легковые автомобили → марки …), чтобы парсер мог работать с любой рубрикой по её id.
Источник: страница рубрики /api/v2/spa/adverts/listing/?rubric=<id> (поля rubric и child_rubrics).
Верхние рубрики — из рубрикатора.

По желанию (--with-filters) для каждой рубрики сохраняются подписи и коды характеристик из её фильтров.

Запуск из корня проекта:
    python -m scripts.build_rubrics --root 121 --max-depth 3   # проверка: только «Недвижимость»
    python -m scripts.build_rubrics --max-depth 2              # верхние рубрики и их подрубрики (~180 запросов)
    python -m scripts.build_rubrics                            # всё дерево (~1 500 запросов, ~30 мин)
    python -m scripts.build_rubrics --root 217 --with-filters  # рубрика с кодами характеристик

Пишет:
    data/somon.db: dict_rubrics (с --with-filters ещё dict_attr_labels, dict_attr_codes)
    data/recon/rubrics_tree.json — дерево в читаемом виде
"""

import argparse
import sqlite3
from collections import Counter, deque
from typing import Any

from somontj import api, client, config, db, dictionaries
from somontj.jsonfile import save_json


def start_rubric_ids(root: int | None) -> list[int]:
    """С каких рубрик начинать обход: заданная рубрика или все верхние из рубрикатора."""
    if root is not None:
        return [root]
    return [rubric["id"] for rubric in api.get_rubricator()]


def crawl_tree(
    connection: sqlite3.Connection,
    start_ids: list[int],
    max_depth: int | None,
    with_filters: bool,
) -> list[dict[str, Any]]:
    """Обход дерева в ширину. Каждая рубрика — один запрос (плюс один на фильтры). Возвращает строки рубрик."""
    queue = deque(start_ids)
    rows: list[dict[str, Any]] = []
    filter_errors: list[int] = []

    while queue:
        rubric_id = queue.popleft()
        page = api.get_rubric_page(rubric_id)
        rubric = page["rubric"]
        ancestors = rubric.get("ancestors") or []
        children = page.get("child_rubrics") or []
        level = len(ancestors) + 1

        row = {
            "rubric_id": rubric["id"],
            "parent_id": ancestors[-1]["id"] if ancestors else None,
            "level": level,
            "name": rubric["name"],
            "slug": rubric["slug"],
            "path": api.rubric_path(rubric),
            "adv_count": page.get("count"),
            "children_count": len(children),
            "fetched_at": db.now_utc(),
        }
        dictionaries.save_rubric(connection, row)
        rows.append(row)

        if with_filters:
            try:
                dictionaries.save_attr_codes(connection, row["rubric_id"], row["path"])
            except client.NotFoundError:
                filter_errors.append(row["rubric_id"])

        go_deeper = max_depth is None or level < max_depth
        if go_deeper:
            queue.extend(child["id"] for child in children)

        if len(rows) % config.COMMIT_EVERY == 0:
            connection.commit()
        if len(rows) % 25 == 0:
            print(f"    обработано {len(rows)}, в очереди {len(queue)}")

    connection.commit()
    if filter_errors:
        print(f"    фильтров нет (404) у рубрик: {filter_errors}")
    return rows


def build_tree(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Плоский список рубрик → вложенное дерево для JSON."""
    nodes = {
        row["rubric_id"]: {
            "id": row["rubric_id"],
            "name": row["name"],
            "path": row["path"],
            "adv_count": row["adv_count"],
            "children": [],
        }
        for row in rows
    }
    roots: list[dict[str, Any]] = []
    for row in rows:
        parent = nodes.get(row["parent_id"]) if row["parent_id"] is not None else None
        if parent is None:
            roots.append(nodes[row["rubric_id"]])
        else:
            parent["children"].append(nodes[row["rubric_id"]])
    return roots


def print_summary(rows: list[dict[str, Any]]) -> None:
    levels = Counter(row["level"] for row in rows)
    print(f"Рубрик всего: {len(rows)}; по уровням: {dict(sorted(levels.items()))}")
    leaves = [row for row in rows if row["children_count"] == 0]
    print(f"Конечных (без подрубрик): {len(leaves)}")
    too_big = [row for row in leaves if (row["adv_count"] or 0) > config.MAX_RESULTS_PER_QUERY]
    print(f"Конечных больше {config.MAX_RESULTS_PER_QUERY} объявлений (обход делится по цене): {len(too_big)}")

    print("Первые два уровня:")
    for row in rows:
        if row["level"] <= 2:
            indent = "    " * row["level"]
            counts = f"({row['adv_count']}), подрубрик: {row['children_count']}"
            print(f"{indent}{row['rubric_id']:>5}  {row['name']} {counts}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Справочник рубрик somon.tj")
    parser.add_argument("--root", type=int, default=None, help="обходить только эту рубрику и её подрубрики")
    parser.add_argument("--max-depth", type=int, default=None, help="самый глубокий уровень (1 = только верхние)")
    parser.add_argument("--with-filters", action="store_true", help="сохранить подписи и коды характеристик")
    args = parser.parse_args()

    connection = db.connect()
    dictionaries.ensure_rubrics_table(connection)
    print(f"БД: {config.DB_PATH}")
    print(f"Корень: {args.root or 'все верхние рубрики'}; глубина: {args.max_depth or 'вся'}; "
          f"фильтры: {'да' if args.with_filters else 'нет'}\n")

    print("## 1. Обход дерева рубрик")
    rows = crawl_tree(connection, start_rubric_ids(args.root), args.max_depth, args.with_filters)

    print("\n## 2. Итог")
    print_summary(rows)

    tree_path = config.RECON_DIR / "rubrics_tree.json"
    save_json(build_tree(rows), tree_path)
    print(f"\nЗаписано: {config.DB_PATH} (dict_rubrics), {tree_path}")


if __name__ == "__main__":
    main()
