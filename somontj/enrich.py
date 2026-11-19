"""Выводимые поля чистого слоя: история цены, дубли объявлений, агент или собственник.

Все пороги и слова — settings/settings.json (разделы changes, duplicates, seller_kind).
"""

import re
import sqlite3
from collections import defaultdict
from typing import Any

from somontj import config

AGENT = "агент"
OWNER = "собственник (вероятно)"
UNKNOWN = "не определено"


# ---------- История цены ----------


def price_history(connection: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    """По raw_ad_changes: первая известная цена, сколько раз менялась, когда последний раз, всего изменений."""
    result: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"price_first": None, "price_changes": 0, "price_changed_at": None, "changes_count": 0},
    )
    rows = connection.execute("SELECT ad_id, changed_at, field, old_value FROM raw_ad_changes ORDER BY changed_at")
    for row in rows:
        info = result[row["ad_id"]]
        info["changes_count"] += 1
        if row["field"] != "price":
            continue
        if info["price_first"] is None:
            info["price_first"] = _to_int(row["old_value"])  # цена до первого замеченного изменения
        info["price_changes"] += 1
        info["price_changed_at"] = row["changed_at"]
    return dict(result)


def _to_int(value: str | None) -> int | None:
    try:
        return round(float(value)) if value is not None else None
    except ValueError:
        return None


def price_change_pct(price_first: int | None, price_now: int | None) -> float | None:
    if not price_first or price_now is None:
        return None
    return round((price_now - price_first) / price_first * 100, 1)


# ---------- Дубли ----------


def normalize_for_duplicates(text: str | None) -> str | None:
    """Описание для сравнения: строчные, без знаков и лишних пробелов. Короче порога — не сравниваем."""
    if not text:
        return None
    normalized = re.sub(r"\W+", " ", text.lower()).strip()
    return normalized if len(normalized) >= config.DUPLICATE_MIN_DESCRIPTION else None


def duplicate_groups(
    ads: list[dict[str, Any]],
    photo_md5_by_ad: dict[int, set[str]],
) -> dict[int, dict[str, int]]:
    """Группы дублей: объявления связаны, если у них одинаковое описание или одинаковый файл фото.

    Связи транзитивны (A=B по тексту, B=C по фото → A, B, C в одной группе).
    Возвращает ad_id → {"group": номер, "count": объявлений в группе, "sellers": разных авторов}.
    """
    parent = {ad["ad_id"]: ad["ad_id"] for ad in ads}

    def root(ad_id: int) -> int:
        while parent[ad_id] != ad_id:
            parent[ad_id] = parent[parent[ad_id]]
            ad_id = parent[ad_id]
        return ad_id

    def join(first: int, second: int) -> None:
        parent[root(first)] = root(second)

    by_key: dict[str, list[int]] = defaultdict(list)
    for ad in ads:
        text_key = normalize_for_duplicates(ad["description"])
        if text_key:
            by_key["text:" + text_key].append(ad["ad_id"])
        for md5 in photo_md5_by_ad.get(ad["ad_id"], set()):
            by_key["photo:" + md5].append(ad["ad_id"])
    for ad_ids in by_key.values():
        for other in ad_ids[1:]:
            join(ad_ids[0], other)

    members: dict[int, list[int]] = defaultdict(list)
    for ad in ads:
        members[root(ad["ad_id"])].append(ad["ad_id"])
    seller_of = {ad["ad_id"]: ad["seller_id"] for ad in ads}

    result: dict[int, dict[str, int]] = {}
    for group_ads in members.values():
        if len(group_ads) < 2:
            continue
        group_id = min(group_ads)
        sellers = len({seller_of[ad_id] for ad_id in group_ads})
        for ad_id in group_ads:
            result[ad_id] = {"group": group_id, "count": len(group_ads), "sellers": sellers}
    return result


# ---------- Правдоподобность площади и цены ----------


def check_area_and_price(
    area: float | None,
    rooms: int | None,
    price: int | None,
) -> tuple[float | None, float | None, list[tuple[str, str]]]:
    """Площадь и цена за м² после проверки и список подозрительного. Границы — settings.json: cleaning.plausible.

    Возвращает (площадь или None, цена за м² или None, [(вид проблемы, текст)]).
    Виды: area_small, area_big, price_low, price_per_m2.
    """
    limits = config.PLAUSIBLE
    issues: list[tuple[str, str]] = []
    area_ok = area
    if area is not None:
        too_small = area < float(limits["area_min_m2"])
        too_big = rooms is not None and rooms > 0 and area / rooms > float(limits["area_max_m2_per_room"])
        if too_small:
            issues.append(("area_small", f"площадь {area:g} м² < {limits['area_min_m2']}"))
        if too_big:
            issues.append(("area_big", f"площадь {area:g} м² — больше {limits['area_max_m2_per_room']} м² на комнату"))
        if too_small or too_big:
            area_ok = None

    if price is not None and price < float(limits["price_min"]):
        issues.append(("price_low", f"цена {price} < {limits['price_min']}"))

    price_per_m2 = None
    if price is not None and area_ok:
        price_per_m2 = round(price / area_ok, 1)
        outside = not float(limits["price_per_m2_min"]) <= price_per_m2 <= float(limits["price_per_m2_max"])
        if outside:
            limits_text = f"{limits['price_per_m2_min']}–{limits['price_per_m2_max']}"
            issues.append(("price_per_m2", f"цена за м² {price_per_m2:g} вне {limits_text}"))
    return area_ok, price_per_m2, issues


# ---------- Агент или собственник ----------


def seller_kind(seller: dict[str, Any], seller_texts: list[str]) -> tuple[str, str]:
    """Тип автора по признакам (не проверено на сайте — это оценка). Возвращает (тип, причина)."""
    rules = config.SELLER_KIND
    ads_count = seller.get("ads_count") or 0
    if seller.get("account_type") == "business" or seller.get("is_company"):
        return AGENT, "аккаунт компании на сайте"
    if ads_count >= int(rules["agent_min_ads"]):
        return AGENT, f"объявлений на сайте: {ads_count} (порог {rules['agent_min_ads']})"
    all_text = " ".join(seller_texts).lower()
    found_words = [word for word in rules["agent_words"] if word in all_text]
    if found_words:
        return AGENT, f"в тексте объявлений: {', '.join(found_words)}"
    if ads_count <= int(rules["owner_max_ads"]):
        return OWNER, f"объявлений на сайте: {ads_count}, признаков агента нет"
    return UNKNOWN, f"объявлений на сайте: {ads_count}, признаков агента нет"
