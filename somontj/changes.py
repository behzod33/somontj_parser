"""История изменений объявлений: сравнение прежней и новой версии из списка /api/items/.

Какие поля сравниваются — settings.json, раздел changes (tracked_fields). Изменения пишутся в raw_ad_changes.
Если поменялось поле из card_fields, подробная карточка помечается устаревшей (raw_ads.card_outdated_at)
и crawl_details загрузит её заново.
"""

import json
import sqlite3
from typing import Any

from somontj import clean, config


def tracked_value(item: dict[str, Any], field: str) -> str | None:
    """Значение поля для сравнения, строкой. Фото — список id, характеристики — JSON с сортировкой ключей."""
    if field == "images":
        return ",".join(str(image["id"]) for image in item.get("images") or [])
    if field == "attrs":
        return json.dumps(item.get("attrs") or {}, ensure_ascii=False, sort_keys=True)
    value = item.get(field)
    return None if value is None else str(value)


def detect(old_item: dict[str, Any], new_item: dict[str, Any]) -> list[tuple[str, str | None, str | None]]:
    """Список изменений: (поле, было, стало)."""
    found = []
    for field in config.TRACKED_FIELDS:
        old_value = tracked_value(old_item, field)
        new_value = tracked_value(new_item, field)
        if old_value != new_value:
            found.append((field, old_value, new_value))
    return found


def record(connection: sqlite3.Connection, ad_id: int, new_item: dict[str, Any], now: str) -> list[str]:
    """Сравнивает новую версию объявления с сохранённой, пишет изменения. Возвращает изменившиеся поля."""
    row = connection.execute("SELECT listing_json, card_json FROM raw_ads WHERE ad_id = ?", (ad_id,)).fetchone()
    if row is None:
        return []  # новое объявление — сравнивать не с чем
    found = detect(json.loads(row["listing_json"]), new_item)
    for field, old_value, new_value in found:
        connection.execute(
            "INSERT INTO raw_ad_changes (ad_id, changed_at, field, old_value, new_value) VALUES (?, ?, ?, ?, ?)",
            (ad_id, now, field, old_value, new_value),
        )
    card_changed = any(field in config.CARD_FIELDS for field, _, _ in found)
    if card_changed and row["card_json"] is not None:
        connection.execute("UPDATE raw_ads SET card_outdated_at = ? WHERE ad_id = ?", (now, ad_id))
    return [field for field, _, _ in found]


# Подписи полей для мини-сайта
FIELD_LABELS = {
    "price": "цена",
    "title": "заголовок",
    "description": "описание",
    "raise_dt": "поднято",
    "images": "фото",
    "attrs": "характеристики",
    "city": "город",
}


def describe_change(field: str, old_value: str | None, new_value: str | None) -> str:
    """Изменение одной строкой для показа: «цена: 5000 → 4500», «фото: 8 → 9 шт.»."""
    label = FIELD_LABELS.get(field, field)
    if field == "images":
        old_count = len(old_value.split(",")) if old_value else 0
        new_count = len(new_value.split(",")) if new_value else 0
        return f"{label}: {old_count} → {new_count} шт." if old_count != new_count else f"{label}: заменены"
    if field in ("description", "attrs", "title"):
        return f"{label}: изменено"
    if field == "raise_dt":
        return f"{label}: {clean.parse_site_datetime(new_value) or new_value} UTC"
    return f"{label}: {old_value} → {new_value}"
