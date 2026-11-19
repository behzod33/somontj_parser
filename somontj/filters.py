"""Фильтры скачивания: что именно забирать с сайта.

Откуда берутся фильтры (по порядку, следующее дополняет и переопределяет предыдущее):
    1. JSON-файл фильтра: по умолчанию filters/default.json, другой — --filters-file filters/<имя>.json,
       без файла — --no-filters-file (вся рубрика);
    2. параметры командной строки: --rubric, --price-min, --price-max, --city, --filter КЛЮЧ=ЗНАЧЕНИЕ.

Формат файла (новый файл удобнее всего получить из ссылки сайта: python -m scripts.filter_from_url "<ссылка>"):
    {
      "description": "что это за выборка",
      "source_url": "ссылка на сайт с этим фильтром (для справки)",
      "rubric": 217,
      "filters": {
        "city": 511,
        "price_min": 3000,
        "attrs__otoplenie": 10,
        "attrs__ploshad_min": 50
      }
    }

Ключи фильтров передаются в API списка /api/items/ как есть. Проверено, что сайт их применяет:
    price_min, price_max          цена от / до
    city                          город (id из dict_locations: 511 Душанбе, 512 Худжанд …)
    attrs__<поле>=<код>           характеристика по коду: attrs__remont=1 (новый ремонт)
    attrs__<поле>_min / _max      числовая характеристика: attrs__ploshad_min=50, attrs__etaj_max=5
    q                             поиск по тексту объявления
Фильтры, которые применяет сам парсер (см. LOCAL_FILTER_KEYS):
    rooms_min, rooms_max          число комнат от / до
    max_age_days                  опубликовано или поднято за последние N дней

ВНИМАНИЕ: неизвестный фильтр сайт молча игнорирует и отдаёт все объявления. Поэтому ключи проверяются
по справочнику характеристик рубрики (check_filter_keys).
"""

import argparse
import sqlite3
from pathlib import Path
from typing import Any

from somontj import config
from somontj.api import Filters
from somontj.jsonfile import load_json

# Фильтры, которые не относятся к характеристикам рубрики
GENERAL_FILTER_KEYS = {"price_min", "price_max", "city", "q"}
# Фильтры, которые применяет сам парсер (сайт их не поддерживает), в API не передаются:
#   rooms_min / rooms_max — число комнат: обходятся подрубрики «N-комнатные» из этого диапазона
#                           (несколько подрубрик в одном запросе API не принимает — проверено, 404);
#   max_age_days          — объявление опубликовано или поднято не раньше N дней назад
#                           (фильтр по дате API игнорирует — проверено); старые не сохраняются.
LOCAL_FILTER_KEYS = {"rooms_min", "rooms_max", "max_age_days"}
# Фильтры, которые нельзя задавать в filters: ими управляет сам парсер (рубрика задаётся полем rubric)
RESERVED_KEYS = {"rubric", "page", "page_size"}


def add_filter_arguments(parser: argparse.ArgumentParser) -> None:
    """Добавляет в командную строку рубрику, файл фильтра и отдельные фильтры."""
    parser.add_argument("--rubric", type=int, default=None, help="рубрика; по умолчанию — из файла фильтра")
    parser.add_argument(
        "--filters-file",
        type=Path,
        default=config.DEFAULT_FILTERS_FILE,
        help=f"JSON-файл фильтра (по умолчанию {config.DEFAULT_FILTERS_FILE.relative_to(config.PROJECT_DIR)})",
    )
    parser.add_argument("--no-filters-file", action="store_true", help="не брать файл фильтра")
    parser.add_argument("--price-min", type=int, default=None, help="цена от, сомони")
    parser.add_argument("--price-max", type=int, default=None, help="цена до, сомони")
    parser.add_argument("--city", type=int, default=None, help="id города (511 Душанбе, 512 Худжанд)")
    parser.add_argument("--rooms-min", type=int, default=None, help="комнат от")
    parser.add_argument("--rooms-max", type=int, default=None, help="комнат до")
    parser.add_argument("--max-age-days", type=int, default=None, help="опубликовано или поднято за последние N дней")
    parser.add_argument(
        "--filter",
        action="append",
        default=[],
        metavar="КЛЮЧ=ЗНАЧЕНИЕ",
        help="любой фильтр сайта, можно несколько раз: --filter attrs__remont=1 --filter attrs__ploshad_min=50",
    )


def load_filter_file(path: Path) -> dict[str, Any]:
    """Читает и проверяет JSON-файл фильтра. Возвращает {"rubric", "filters", "description"}."""
    assert path.exists(), f"Нет файла фильтра {path}"
    data = load_json(path)
    assert isinstance(data, dict), f"{path}: ожидается объект JSON"
    assert isinstance(data.get("rubric"), int), f"{path}: поле rubric должно быть числом (id рубрики)"
    file_filters = data.get("filters", {})
    assert isinstance(file_filters, dict), f"{path}: поле filters должно быть объектом"
    for key, value in file_filters.items():
        assert key not in RESERVED_KEYS, f"{path}: ключ {key} нельзя задавать в filters (рубрика — поле rubric)"
        assert isinstance(value, (int, str)), f"{path}: значение {key} должно быть числом или строкой"
    return {
        "rubric": data["rubric"],
        "filters": dict(file_filters),
        "description": data.get("description", ""),
    }


def resolve(args: argparse.Namespace) -> tuple[int, Filters, str]:
    """Итоговые рубрика и фильтры: файл + командная строка. Возвращает (рубрика, фильтры, откуда взяты)."""
    rubric_id = config.DEFAULT_RUBRIC_ID
    result: Filters = {}
    source = "без файла фильтра"

    if not args.no_filters_file:
        file_data = load_filter_file(args.filters_file)
        rubric_id = file_data["rubric"]
        result.update(file_data["filters"])
        source = f"{args.filters_file} — {file_data['description']}"

    if args.rubric is not None:
        rubric_id = args.rubric
    if args.price_min is not None:
        result["price_min"] = args.price_min
    if args.price_max is not None:
        result["price_max"] = args.price_max
    if args.city is not None:
        result["city"] = args.city
    if args.rooms_min is not None:
        result["rooms_min"] = args.rooms_min
    if args.rooms_max is not None:
        result["rooms_max"] = args.rooms_max
    if args.max_age_days is not None:
        result["max_age_days"] = args.max_age_days
    for text in args.filter:
        if "=" not in text:
            raise SystemExit(f"Фильтр должен быть вида КЛЮЧ=ЗНАЧЕНИЕ, получено: {text}")
        key, value = text.split("=", 1)
        key = key.strip()
        if key in RESERVED_KEYS:
            raise SystemExit(f"Фильтр {key} задаётся не так: рубрика — через --rubric")
        result[key] = value.strip()
    return rubric_id, result, source


def filters_to_cli(filters: Filters) -> list[str]:
    """Словарь фильтров → параметры командной строки (чтобы передать в другой скрипт)."""
    cli: list[str] = []
    for key, value in filters.items():
        cli.extend(["--filter", f"{key}={value}"])
    return cli


def attribute_key(filter_key: str) -> str:
    """attrs__ploshad_min → attrs__ploshad; attrs__remont → attrs__remont."""
    for suffix in ("_min", "_max"):
        if filter_key.endswith(suffix):
            return filter_key[: -len(suffix)]
    return filter_key


def check_filter_keys(connection: sqlite3.Connection, rubric_id: int, filters: Filters) -> list[str]:
    """Возвращает ключи фильтров, которых нет ни среди общих, ни среди характеристик рубрики."""
    known_attributes = {
        row["attr_key"]
        for row in connection.execute("SELECT attr_key FROM dict_attr_labels WHERE rubric_id = ?", (rubric_id,))
    }
    unknown: list[str] = []
    for key in filters:
        is_general = key in GENERAL_FILTER_KEYS or key in LOCAL_FILTER_KEYS
        is_attribute = attribute_key(key) in known_attributes
        if not is_general and not is_attribute:
            unknown.append(key)
    return unknown


def split_local(filters: Filters) -> tuple[Filters, Filters]:
    """Фильтры → (для API сайта, для парсера)."""
    api_filters = {key: value for key, value in filters.items() if key not in LOCAL_FILTER_KEYS}
    local_filters = {key: value for key, value in filters.items() if key in LOCAL_FILTER_KEYS}
    return api_filters, local_filters


def describe(filters: Filters) -> str:
    """Фильтры одной строкой для печати и журнала."""
    if not filters:
        return "без фильтров"
    return ", ".join(f"{key}={value}" for key, value in filters.items())
