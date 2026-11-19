"""Запись справочников в БД: рубрики, города, подписи и коды характеристик."""

import re
import sqlite3
from typing import Any

from somontj import api, config, db
from somontj.jsonfile import load_json

# Источник кода в числовом поле: остальные значения поля — обычные числа, а не коды
RANGE_CODE_SOURCE = "filters_range"


def save_rubric(connection: sqlite3.Connection, row: dict[str, Any]) -> None:
    """Одна рубрика → dict_rubrics (ключи row = колонки таблицы).

    Если children_count неизвестен (NULL), уже записанное значение не затирается.
    """
    connection.execute(
        """
        INSERT INTO dict_rubrics
            (rubric_id, parent_id, level, name, slug, path, adv_count, children_count, fetched_at)
        VALUES
            (:rubric_id, :parent_id, :level, :name, :slug, :path, :adv_count, :children_count, :fetched_at)
        ON CONFLICT (rubric_id) DO UPDATE SET
            parent_id = excluded.parent_id,
            level = excluded.level,
            name = excluded.name,
            slug = excluded.slug,
            path = excluded.path,
            adv_count = excluded.adv_count,
            children_count = COALESCE(excluded.children_count, dict_rubrics.children_count),
            fetched_at = excluded.fetched_at
        """,
        row,
    )


def save_locations(connection: sqlite3.Connection) -> int:
    """Города → dict_locations. Возвращает число городов."""
    locations = api.get_locations()
    for location in locations:
        coordinates = location.get("coordinates") or {}
        connection.execute(
            "INSERT OR REPLACE INTO dict_locations (city_id, name, slug, latitude, longitude) VALUES (?, ?, ?, ?, ?)",
            (location["id"], location["name"], location.get("slug"), coordinates.get("lat"), coordinates.get("lng")),
        )
    return len(locations)


def save_attr_codes(connection: sqlite3.Connection, rubric_id: int, path: str) -> int:
    """Подписи и коды характеристик рубрики → dict_attr_labels, dict_attr_codes. Возвращает число кодов.

    Источники: фильтры рубрики (API) и файл разведки data/recon/codes_rubric<id>.json (коды, найденные по HTML).
    """
    codes_written = 0
    for item in api.get_filters(path)["filters"]:
        connection.execute(
            "INSERT OR REPLACE INTO dict_attr_labels (rubric_id, attr_key, label) VALUES (?, ?, ?)",
            (rubric_id, item["slug"], item["name"]),
        )
        if item["item_type"] == "text_range":
            # Числовое поле (цена, площадь, этаж): варианты — шкала фильтра. Но часть значений — коды:
            # этаж 17 = «Цокольный», 170 = «17» (проверено по заголовкам). Берём варианты, где подпись не равна
            # числу-коду («10м²» для 10 — не код, «Цокольный» для 17 — код).
            for code, text in item.get("choices") or []:
                label_digits = re.sub(r"\D", "", str(text))
                if label_digits != str(code):
                    connection.execute(
                        "INSERT OR REPLACE INTO dict_attr_codes VALUES (?, ?, ?, ?, ?, ?)",
                        (rubric_id, item["slug"], item["name"], str(code), text, RANGE_CODE_SOURCE),
                    )
                    codes_written += 1
            continue
        for code, text in item.get("choices") or []:
            connection.execute(
                "INSERT OR REPLACE INTO dict_attr_codes VALUES (?, ?, ?, ?, ?, ?)",
                (rubric_id, item["slug"], item["name"], str(code), text, "filters"),
            )
            codes_written += 1

    recon_codes_path = config.RECON_DIR / f"codes_rubric{rubric_id}.json"
    if recon_codes_path.exists():
        for attr_key, info in load_json(recon_codes_path).items():
            connection.execute(
                "INSERT OR REPLACE INTO dict_attr_labels (rubric_id, attr_key, label) VALUES (?, ?, ?)",
                (rubric_id, attr_key, info["label"]),
            )
            for code, code_info in info["codes"].items():
                connection.execute(
                    "INSERT OR REPLACE INTO dict_attr_codes VALUES (?, ?, ?, ?, ?, ?)",
                    (rubric_id, attr_key, info["label"], code, code_info["text"], code_info["source"]),
                )
                codes_written += 1
    return codes_written


def ensure_rubrics_table(connection: sqlite3.Connection) -> None:
    """Если dict_rubrics создана старой версией схемы (без колонки level) — пересоздаёт её.

    Справочник перезаполняемый: данные восстанавливаются следующим запуском build_rubrics / crawl_listing.
    """
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(dict_rubrics)")}
    if "level" not in columns:
        connection.execute("DROP TABLE IF EXISTS dict_rubrics")
        connection.executescript(db.SCHEMA)
