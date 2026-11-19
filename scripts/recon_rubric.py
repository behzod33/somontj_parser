"""АНАЛИЗ — подробная разведка одной рубрики (по умолчанию 217 «Аренда квартир»).

Задача: скачать все объявления рубрики, посмотреть, какие поля заполнены, расшифровать коды
характеристик и оценить объём фото.

Источники: API списка объявлений, фильтры рубрики, справочник городов, HTML-страницы объявлений
(только для кодов, которых нет в фильтрах).

Запуск из корня проекта:
    python -m scripts.recon_rubric
    python -m scripts.recon_rubric --rubric 216

Создаёт файлы в data/recon/:
    items_rubric<id>_page<N>.json  — все объявления рубрики, по 500 на файл
    filters_rubric<id>.json        — фильтры рубрики
    codes_rubric<id>.json          — расшифровка кодов характеристик
    html/adv_<id>.html             — HTML-страницы, по которым расшифрованы коды
"""

import argparse
import re
from collections import Counter
from datetime import datetime
from typing import Any

from somontj import api, clean, client, config
from somontj.jsonfile import save_json
from somontj.recon_files import items_page_path, load_saved_items

# Настройки — в settings/settings.json, раздел recon:
# подписи характеристик на HTML-странице для полей, которых нет в фильтрах рубрики
EXTRA_HTML_LABELS: dict[str, str] = config.RECON["extra_html_labels"]
# подписи, которые тоже встречаются в блоке характеристик (нужны, чтобы найти конец значения)
OTHER_HTML_LABELS: list[str] = config.RECON["other_html_labels"]
# если у поля больше разных значений, это не код, а свободный текст
MAX_CODES_IN_FIELD = int(config.RECON["max_codes_in_field"])

HTML_DIR = config.RECON_DIR / "html"


def step_1_rubric_info(rubric_id: int) -> dict[str, Any]:
    print("## 1. Рубрика")
    rubric = api.find_rubric(api.get_rubricator(), rubric_id)
    count = api.count_items({"rubric": rubric_id})
    print(f"{rubric['id']} {rubric['path']} «{rubric['name']}»: объявлений {count}")

    fits_one_query = count <= config.MAX_RESULTS_PER_QUERY
    assert fits_one_query, (
        f"В рубрике {count} объявлений, больше лимита {config.MAX_RESULTS_PER_QUERY}. "
        "Для неё нужен обход с делением по цене (будет в парсере)."
    )
    print("OK: рубрика помещается в один обход\n")
    return rubric


def step_2_download_items(rubric_id: int) -> list[dict[str, Any]]:
    print("## 2. Скачивание всех объявлений рубрики")
    rows_total = 0
    for page, data in api.iter_items_pages({"rubric": rubric_id}):
        path = items_page_path(rubric_id, page)
        save_json(data, path)
        rows_total += len(data["results"])
        print(f"    страница {page}: {len(data['results'])} объявлений, count={data['count']} → {path.name}")

    items = load_saved_items(rubric_id)
    print(f"Строк скачано: {rows_total}")
    print(f"Удалили дублей по id: {rows_total - len(items)} (новые объявления сдвигают страницы во время обхода)")
    print(f"Осталось уникальных: {len(items)}\n")
    return items


def step_3_filters(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    print("## 3. Фильтры рубрики (официальная расшифровка кодов)")
    filters = api.get_filters(rubric["path"])["filters"]
    path = config.RECON_DIR / f"filters_rubric{rubric['id']}.json"
    save_json(filters, path)
    for item in filters:
        print(f"    {item['slug']:<32} {item['name']:<20} {item['item_type']:<12} вариантов: {len(item['choices'])}")
    print(f"Записано: {path}\n")
    return filters


def step_4_fields(items: list[dict[str, Any]]) -> None:
    print("## 4. Поля объявлений")
    subrubrics = Counter(item["rubric"] for item in items)
    print("Подрубрики (поле rubric):", dict(subrubrics.most_common()))

    attr_filled: Counter[str] = Counter()
    attr_values: dict[str, set[str]] = {}
    for item in items:
        for key, value in item["attrs"].items():
            if value in (None, ""):
                continue
            attr_filled[key] += 1
            attr_values.setdefault(key, set()).add(str(value))
    print("Характеристики (заполнено / разных значений):")
    for key, filled in attr_filled.most_common():
        print(f"    {key:<32} {filled:>6} / {len(attr_values[key])}")

    currencies = Counter(item["currency"] for item in items)
    prices_not_numeric = [item["id"] for item in items if not str(item["price"]).isdigit()]
    print(f"Валюты: {dict(currencies)}; цен не числом: {len(prices_not_numeric)}")

    created = [datetime.strptime(item["created_dt"], "%a, %d %b %Y %H:%M:%S UTC") for item in items]
    print(f"Дата создания: от {min(created):%Y-%m-%d} до {max(created):%Y-%m-%d}")

    sellers = {item["user"]["id"] for item in items}
    phones_filled = sum(1 for item in items if item["user"].get("phone"))
    print(f"Продавцов: {len(sellers)}; телефон заполнен без входа: {phones_filled}")
    phone_permissions = Counter(item["permissions"]["phone"] for item in items)
    print(f"Можно показать телефон (permissions.phone): {dict(phone_permissions)}")
    print()


def step_5_cities(items: list[dict[str, Any]]) -> None:
    print("## 5. Города и координаты")
    locations = {location["id"]: location for location in api.get_locations()}
    city_counts = Counter(item["city"] for item in items)

    for city_id, count in city_counts.most_common():
        location = locations.get(city_id)
        name = location["name"] if location else "нет в справочнике"
        placeholder_count = 0
        if location:
            center = location["coordinates"]
            for item in items:
                if item["city"] != city_id or not item.get("coordinates"):
                    continue
                point = item["coordinates"]
                if clean.is_near(point["latitude"], point["longitude"], center["lat"], center["lng"]):
                    placeholder_count += 1
        print(f"    {city_id:>4} {name:<28} объявлений {count:>5}, координаты = центр города: {placeholder_count}")
    print()


def _page_text(item: dict[str, Any]) -> str:
    """HTML-страница объявления без тегов и скриптов. Страница сохраняется в data/recon/html/."""
    path = HTML_DIR / f"adv_{item['id']}.html"
    if path.exists():
        html = path.read_text(encoding="utf-8")
    else:
        html = client.fetch_text(api.advert_page_url(item))
        HTML_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
    without_scripts = re.sub(r"<script[\s\S]*?</script>", " ", html)
    without_tags = re.sub(r"<[^>]+>", " ", without_scripts)
    return re.sub(r"\s+", " ", without_tags)


def _value_from_html(item: dict[str, Any], label: str, all_labels: list[str]) -> str:
    """Текст значения после «Подпись:» до следующей подписи."""
    next_label = "|".join(re.escape(text) for text in all_labels)
    pattern = re.escape(label) + r"\s*:\s*(.+?)\s+(?:" + next_label + r")\s*:"
    match = re.search(pattern, _page_text(item))
    return match.group(1).strip() if match else "?"


def step_6_decode_codes(rubric_id: int, items: list[dict[str, Any]], filters: list[dict[str, Any]]) -> None:
    print("## 6. Расшифровка кодов характеристик")
    filters_by_slug = {item["slug"]: item for item in filters}
    all_labels = [item["name"] for item in filters] + list(EXTRA_HTML_LABELS.values()) + OTHER_HTML_LABELS

    attr_keys = sorted({key for item in items for key in item["attrs"]})
    decoded: dict[str, Any] = {}
    for attr in attr_keys:
        values = {str(item["attrs"][attr]) for item in items if item["attrs"].get(attr) not in (None, "")}
        attr_filter = filters_by_slug.get(attr)
        is_number = attr_filter is not None and attr_filter["item_type"] == "text_range"
        is_code = all(value.isdigit() for value in values) and len(values) <= MAX_CODES_IN_FIELD
        if is_number or not is_code:
            print(f"    {attr}: не код (число или свободный текст), пропускаем")
            continue

        label = attr_filter["name"] if attr_filter else EXTRA_HTML_LABELS.get(attr, "?")
        codes: dict[str, dict[str, str]] = {}
        if attr_filter:
            for code, text in attr_filter["choices"]:
                codes[str(code)] = {"text": text, "source": "filters"}

        for code in sorted(values - set(codes), key=int):
            example = next(item for item in items if str(item["attrs"].get(attr)) == code)
            text = _value_from_html(example, label, all_labels) if label != "?" else "?"
            codes[code] = {"text": text, "source": f"html adv_{example['id']}"}

        decoded[attr] = {"label": label, "codes": codes}
        print(f"    {attr} «{label}»: " + "; ".join(f"{code}={info['text']}" for code, info in codes.items()))

    path = config.RECON_DIR / f"codes_rubric{rubric_id}.json"
    save_json(decoded, path)
    print(f"Записано: {path}\n")


def step_7_photos(items: list[dict[str, Any]]) -> None:
    print("## 7. Фото")
    photo_counts = [len(item["images"]) for item in items]
    total = sum(photo_counts)
    without_photos = sum(1 for count in photo_counts if count == 0)
    average_orig_kb = 115  # средний размер оригинала по выборке при разведке
    hours = total * config.REQUEST_DELAY_SEC / 3600
    print(f"Фото всего: {total}; объявлений без фото: {without_photos}; максимум в объявлении: {max(photo_counts)}")
    print(f"Оценка: оригиналы ~{total * average_orig_kb / 1024 / 1024:.1f} ГБ, скачивание ~{hours:.1f} ч")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Разведка одной рубрики somon.tj")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    args = parser.parse_args()

    config.RECON_DIR.mkdir(parents=True, exist_ok=True)
    rubric = step_1_rubric_info(args.rubric)
    items = step_2_download_items(args.rubric)
    filters = step_3_filters(rubric)
    step_4_fields(items)
    step_5_cities(items)
    step_6_decode_codes(args.rubric, items, filters)
    step_7_photos(items)


if __name__ == "__main__":
    main()
