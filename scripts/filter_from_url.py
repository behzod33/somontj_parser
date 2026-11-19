"""ОТЧЁТ — создание файла фильтра из ссылки сайта.

Задача: настроить фильтр прямо на somon.tj, скопировать ссылку и получить filters/<имя>.json для скачивания.

Как разбирается ссылка, например
    https://somon.tj/nedvizhimost/arenda-kvartir/otoplenie---10/ploshad_min---50/dushanbe/?price_min=3000
    - рубрику определяет сам сайт (его API по этой же ссылке) → rubric;
    - части вида поле---значение → attrs__поле: otoplenie---10 → attrs__otoplenie=10,
      ploshad_min---50 → attrs__ploshad_min=50;
    - часть без «---» → город по slug из справочника городов: dushanbe → city=511;
    - параметры после «?»: price_min, price_max, q; служебные (saved_search, page, ordering) пропускаются.
Проверка: число объявлений на сайте по ссылке = число по нашему фильтру API.

Запуск из корня проекта:
    python -m scripts.filter_from_url "<ссылка>" --name dushanbe_new_50m
    python -m scripts.filter_from_url "<ссылка>" --name default --overwrite   # заменить фильтр по умолчанию

Создаёт: filters/<имя>.json. Скачивание по нему: python -m scripts.run_all --filters-file filters/<имя>.json
"""

import argparse
from typing import Any
from urllib.parse import parse_qs, urlparse

from somontj import api, config
from somontj.jsonfile import save_json

# Параметры ссылки, которые переносятся в фильтр
QUERY_FILTER_KEYS = ["price_min", "price_max", "q"]
# Языковые приставки в адресе
LANGUAGE_PREFIXES = {"tg", "ru"}


def to_value(text: str) -> int | str:
    """'10' → 10; остальное остаётся строкой."""
    return int(text) if text.isdigit() else text


def parse_url(url: str) -> tuple[list[str], dict[str, str]]:
    """Ссылка → (части пути, параметры после '?')."""
    parsed = urlparse(url)
    assert parsed.netloc.endswith("somon.tj"), f"Это не ссылка somon.tj: {url}"
    segments = [segment for segment in parsed.path.split("/") if segment]
    if segments and segments[0] in LANGUAGE_PREFIXES:
        segments = segments[1:]
    query = {key: values[0] for key, values in parse_qs(parsed.query).items() if values}
    return segments, query


def build_filters(
    segments: list[str],
    query: dict[str, str],
    rubric: dict[str, Any],
) -> tuple[api.Filters, list[str]]:
    """Части пути после рубрики и параметры → фильтры API. Возвращает (фильтры, пояснения)."""
    rubric_segments_count = len(api.rubric_path(rubric).split("/"))
    filter_segments = segments[rubric_segments_count:]
    cities_by_slug = {location["slug"]: location for location in api.get_locations()}

    result: api.Filters = {}
    notes: list[str] = []
    for segment in filter_segments:
        if "---" in segment:
            field, value = segment.split("---", 1)
            result[f"attrs__{field}"] = to_value(value)
            continue
        city = cities_by_slug.get(segment)
        assert city is not None, f"Часть ссылки «{segment}» не похожа ни на характеристику, ни на город"
        result["city"] = city["id"]
        notes.append(f"{segment} → city={city['id']} ({city['name']})")

    for key, value in query.items():
        if key in QUERY_FILTER_KEYS:
            result[key] = to_value(value)
        elif key in config.FILTER_URL_IGNORED_KEYS:  # служебные: saved_search, page … (settings.json)
            notes.append(f"параметр {key} пропущен (служебный)")
        else:
            notes.append(f"ВНИМАНИЕ: параметр {key}={value} неизвестен и пропущен — проверьте выборку")
    return result, notes


def explain_attributes(rubric_path: str, result: api.Filters) -> list[str]:
    """Подписи характеристик из фильтров рубрики: attrs__otoplenie=10 → Отопление: Есть."""
    site_filters = {item["slug"]: item for item in api.get_filters(rubric_path)["filters"]}
    lines: list[str] = []
    for key, value in result.items():
        if not key.startswith("attrs__"):
            continue
        base_key = key.removesuffix("_min").removesuffix("_max")
        site_filter = site_filters.get(base_key)
        if site_filter is None:
            lines.append(f"{key}={value}: нет в фильтрах рубрики — проверьте")
            continue
        choices = {str(code): text for code, text in site_filter.get("choices") or []}
        if key.endswith("_min"):
            meaning = f"от {value}"
        elif key.endswith("_max"):
            meaning = f"до {value}"
        else:
            meaning = choices.get(str(value), f"код {value}")
        lines.append(f"{key}={value}: {site_filter['name']} — {meaning}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description="Файл фильтра из ссылки сайта")
    parser.add_argument("url", help="ссылка на страницу сайта с настроенным фильтром (в кавычках)")
    parser.add_argument("--name", required=True, help="имя файла без .json, например dushanbe_new_50m")
    parser.add_argument("--description", default=None, help="описание выборки; по умолчанию — заголовок сайта")
    parser.add_argument("--overwrite", action="store_true", help="перезаписать существующий файл")
    args = parser.parse_args()

    path = config.FILTERS_DIR / f"{args.name}.json"
    assert args.overwrite or not path.exists(), f"Файл {path} уже есть. Другое --name или --overwrite"

    print("## 1. Как сайт понимает ссылку")
    segments, query = parse_url(args.url)
    site_query = "&".join(f"{key}={value}" for key, value in query.items())
    site_page = api.get_site_listing("/".join(segments), site_query)
    rubric = site_page["rubric"]
    print(f"Рубрика: {rubric['id']} {api.rubric_path(rubric)} «{rubric['name']}»")
    print(f"Заголовок: {site_page.get('title')}")
    print(f"Объявлений на сайте: {site_page['count']}\n")

    print("## 2. Фильтр для API")
    result, notes = build_filters(segments, query, rubric)
    for note in notes:
        print(f"    {note}")
    for line in explain_attributes(api.rubric_path(rubric), result):
        print(f"    {line}")
    print(f"Фильтры: {result}\n")

    print("## 3. Проверка")
    our_count = api.count_items({"rubric": rubric["id"], **result})
    print(f"Сайт: {site_page['count']}; наш фильтр: {our_count}")
    assert our_count == site_page["count"], (
        "Число объявлений не совпало — часть фильтра понята неверно. Файл не записан."
    )
    print("OK: совпадает\n")

    filter_file = {
        "description": args.description or site_page.get("title") or "",
        "source_url": args.url,
        "rubric": rubric["id"],
        "filters": result,
    }
    save_json(filter_file, path)
    print(f"Записано: {path}")
    print(f"Скачать: python -m scripts.run_all --filters-file {path.relative_to(config.PROJECT_DIR).as_posix()}")


if __name__ == "__main__":
    main()
