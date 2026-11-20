"""Выводимые поля чистого слоя: история цены, одна квартира в разных объявлениях, агент или собственник.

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


# ---------- Одна квартира в разных объявлениях (дубли) ----------

REASON_PHOTOS = "похожие фото"
REASON_TEXT = "одинаковое описание"
REASON_FILE = "одинаковый файл фото"
HASH_CHUNKS = 8  # хеш делится на 8 байт: при расстоянии ≤ 7 бит хотя бы один байт совпадает целиком


def normalize_for_duplicates(text: str | None) -> str | None:
    """Описание для сравнения: строчные, без знаков и лишних пробелов. Короче порога — не сравниваем."""
    if not text:
        return None
    normalized = re.sub(r"\W+", " ", text.lower()).strip()
    return normalized if len(normalized) >= config.DUPLICATE_MIN_DESCRIPTION else None


def _same_known(first: Any, second: Any) -> bool:
    """Значения совпадают или хотя бы одно неизвестно."""
    return first is None or second is None or first == second


def same_flat_kind(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Город и число комнат не противоречат друг другу — иначе это точно разные квартиры."""
    return _same_known(first["city_id"], second["city_id"]) and _same_known(first["rooms"], second["rooms"])


def area_close(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Площади отличаются не больше чем на duplicates.text_area_tolerance_pct (или хотя бы одна неизвестна)."""
    if first["area_m2"] is None or second["area_m2"] is None:
        return True
    difference = abs(first["area_m2"] - second["area_m2"])
    return difference <= max(first["area_m2"], second["area_m2"]) * config.DUPLICATE_TEXT_AREA_TOLERANCE_PCT / 100


def _near_photos(photos: list[tuple[int, Any, int]]) -> dict[int, set[int]]:
    """Пары похожих фото разных объявлений. photos — [(ad_id, ключ «город, комнаты», хеш)].

    Возвращает номер фото → номера похожих фото других объявлений. Сравниваются только фото с одинаковым
    ключом и хотя бы одним совпадающим байтом хеша (по принципу Дирихле при расстоянии ≤ 7 бит такой байт есть).
    """
    assert config.PHOTO_HASH_MAX_DISTANCE < HASH_CHUNKS, "photo_hash_max_distance должен быть не больше 7"
    buckets: dict[tuple[Any, int, int], list[int]] = defaultdict(list)
    for index, (_ad_id, flat_key, value) in enumerate(photos):
        for chunk in range(HASH_CHUNKS):
            buckets[(flat_key, chunk, (value >> (8 * chunk)) & 0xFF)].append(index)

    near: dict[int, set[int]] = defaultdict(set)
    for members in buckets.values():
        for position, first in enumerate(members):
            for second in members[position + 1:]:
                if photos[first][0] == photos[second][0] or second in near[first]:
                    continue
                distance = (photos[first][2] ^ photos[second][2]).bit_count()
                if distance <= config.PHOTO_HASH_MAX_DISTANCE:
                    near[first].add(second)
                    near[second].add(first)
    return near


def similar_photo_links(
    ads: list[dict[str, Any]],
    hashes_by_ad: dict[int, list[str]],
) -> tuple[set[tuple[int, int]], int]:
    """Пары объявлений с похожими фото. Возвращает (пары ad_id, сколько фото признано общими).

    Пара связывается, если похожих фото у неё не меньше duplicates.min_matching_photos
    (или все фото, если у объявления их меньше). Общие фото — похожие на фото в ≥ generic_photo_min_ads
    объявлениях (логотип агентства, фасад дома): по ним объявления не связываются.
    """
    ad_by_id = {ad["ad_id"]: ad for ad in ads}
    photos: list[tuple[int, Any, int]] = []
    for ad_id, hashes in hashes_by_ad.items():
        ad = ad_by_id.get(ad_id)
        if ad is None:
            continue
        flat_key = (ad["city_id"], ad["rooms"])
        photos.extend((ad_id, flat_key, int(value, 16)) for value in hashes)

    near = _near_photos(photos)
    generic = {
        index
        for index, others in near.items()
        if len({photos[other][0] for other in others}) + 1 >= config.GENERIC_PHOTO_MIN_ADS
    }

    matched: dict[tuple[int, int], dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    for index, others in near.items():
        if index in generic:
            continue
        ad_id = photos[index][0]
        for other in others:
            other_ad = photos[other][0]
            if other in generic:
                continue
            pair = (min(ad_id, other_ad), max(ad_id, other_ad))
            matched[pair][ad_id].add(index)

    links = set()
    for (first, second), photos_by_ad in matched.items():
        matching = min(len(photos_by_ad[first]), len(photos_by_ad[second]))
        needed = min(config.MIN_MATCHING_PHOTOS, len(hashes_by_ad[first]), len(hashes_by_ad[second]))
        if needed >= 1 and matching >= needed:
            links.add((first, second))
    return links, len(generic)


def duplicate_groups(
    ads: list[dict[str, Any]],
    photo_md5_by_ad: dict[int, set[str]],
    photo_links: set[tuple[int, int]],
) -> dict[int, dict[str, Any]]:
    """Группы «одна квартира»: объявления связаны, если у них

    - похожие фото (photo_links из similar_photo_links);
    - одинаковое описание, а комнаты, город и площадь не противоречат друг другу
      (у агентов бывает один текст на разные квартиры — их по площади и комнатам не склеиваем);
    - одинаковый файл фото, а комнаты и город не противоречат.

    Связи транзитивны (A=B по тексту, B=C по фото → A, B, C в одной группе).
    Возвращает ad_id → {"group": номер, "count": объявлений, "sellers": разных авторов, "reason": чем связаны}.
    """
    ad_by_id = {ad["ad_id"]: ad for ad in ads}
    parent = {ad_id: ad_id for ad_id in ad_by_id}
    reasons_of_link: list[tuple[int, str]] = []

    def root(ad_id: int) -> int:
        while parent[ad_id] != ad_id:
            parent[ad_id] = parent[parent[ad_id]]
            ad_id = parent[ad_id]
        return ad_id

    def join(first: int, second: int, reason: str) -> None:
        parent[root(first)] = root(second)
        reasons_of_link.append((first, reason))

    for first, second in photo_links:
        if first in parent and second in parent:
            join(first, second, REASON_PHOTOS)

    by_text: dict[str, list[int]] = defaultdict(list)
    by_file: dict[str, list[int]] = defaultdict(list)
    for ad in ads:
        text_key = normalize_for_duplicates(ad["description"])
        if text_key:
            by_text[text_key].append(ad["ad_id"])
        for md5 in photo_md5_by_ad.get(ad["ad_id"], set()):
            by_file[md5].append(ad["ad_id"])
    for ad_ids in by_text.values():
        for position, first in enumerate(ad_ids):
            for second in ad_ids[position + 1:]:
                first_ad, second_ad = ad_by_id[first], ad_by_id[second]
                if same_flat_kind(first_ad, second_ad) and area_close(first_ad, second_ad):
                    join(first, second, REASON_TEXT)
    for ad_ids in by_file.values():
        for position, first in enumerate(ad_ids):
            for second in ad_ids[position + 1:]:
                if same_flat_kind(ad_by_id[first], ad_by_id[second]):
                    join(first, second, REASON_FILE)

    members: dict[int, list[int]] = defaultdict(list)
    for ad_id in ad_by_id:
        members[root(ad_id)].append(ad_id)
    group_reasons: dict[int, set[str]] = defaultdict(set)
    for ad_id, reason in reasons_of_link:
        group_reasons[root(ad_id)].add(reason)

    result: dict[int, dict[str, Any]] = {}
    reason_order = [REASON_PHOTOS, REASON_TEXT, REASON_FILE]
    for group_root, group_ads in members.items():
        if len(group_ads) < 2:
            continue
        reasons = [reason for reason in reason_order if reason in group_reasons[group_root]]
        info = {
            "group": min(group_ads),
            "count": len(group_ads),
            "sellers": len({ad_by_id[ad_id]["seller_id"] for ad_id in group_ads}),
            "reason": ", ".join(reasons),
        }
        for ad_id in group_ads:
            result[ad_id] = info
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
