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
import json
import re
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


def _source_url_from_broken_json(path: Path) -> str | None:
    """Извлекает source_url, если пользователь удалил блок и оставил лишнюю запятую."""
    text = path.read_text(encoding="utf-8")
    match = re.search(r'"source_url"\s*:\s*("(?:\\.|[^"\\])*")', text)
    if not match:
        return None
    value = json.loads(match.group(1))
    return value if isinstance(value, str) else None


def _url_value(text: str) -> int | str:
    return int(text) if text.isdigit() else text


def _from_source_url(source_url: str) -> dict[str, Any]:
    """Восстанавливает рубрику и фильтры из ссылки на настроенную выдачу сайта."""
    from scripts.filter_from_url import parse_url

    segments, query = parse_url(source_url)
    local = _from_source_url_local(segments, query, source_url)
    if local is not None:
        return local

    from scripts.filter_from_url import build_filters
    from somontj import api

    site_query = "&".join(f"{key}={value}" for key, value in query.items())
    site_page = api.get_site_listing("/".join(segments), site_query)
    rubric = site_page["rubric"]
    file_filters, _notes = build_filters(segments, query, rubric)
    return {
        "rubric": int(rubric["id"]),
        "filters": file_filters,
        "description": site_page.get("title") or "",
        "source_url": source_url,
    }


def _from_source_url_local(
    segments: list[str], query: dict[str, str], source_url: str
) -> dict[str, Any] | None:
    """Разбирает ссылку по уже скачанным dict_rubrics/dict_locations, без сети."""
    if not config.DB_PATH.exists():
        return None
    connection = sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rubric = None
        for row in connection.execute(
            "SELECT rubric_id, path FROM dict_rubrics WHERE path IS NOT NULL"
        ):
            path_segments = [part for part in row["path"].split("/") if part]
            if segments[: len(path_segments)] == path_segments:
                if rubric is None or len(path_segments) > len(rubric[1]):
                    rubric = (int(row["rubric_id"]), path_segments)
        if rubric is None:
            return None

        cities = {
            row["slug"]: int(row["city_id"])
            for row in connection.execute("SELECT city_id, slug FROM dict_locations WHERE slug IS NOT NULL")
        }
    finally:
        connection.close()

    result: Filters = {}
    for segment in segments[len(rubric[1]) :]:
        if "---" in segment:
            field, value = segment.split("---", 1)
            result[f"attrs__{field}"] = _url_value(value)
            continue
        if segment not in cities:
            return None
        result["city"] = cities[segment]
    for key, value in query.items():
        if key in {"price_min", "price_max", "q"}:
            result[key] = _url_value(value)
    return {
        "rubric": rubric[0],
        "filters": result,
        "description": "восстановлено из source_url",
        "source_url": source_url,
    }


def load_filter_file(path: Path) -> dict[str, Any]:
    """Читает фильтр; при удалении файла восстанавливает фильтр из source_url в настройках."""
    if not path.exists():
        if path == config.DEFAULT_FILTERS_FILE and config.DEFAULT_FILTERS_URL:
            result = _from_source_url(config.DEFAULT_FILTERS_URL)
            result["description"] = "файл удалён — восстановлено из source_url"
            return result
        return {
            "rubric": config.DEFAULT_RUBRIC_ID,
            "filters": {},
            "description": "файл отсутствует — без фильтров",
        }
    try:
        data = load_json(path)
    except json.JSONDecodeError:
        source_url = _source_url_from_broken_json(path)
        if not source_url:
            raise SystemExit(
                f"{path}: некорректный JSON и не найден source_url. "
                "Исправьте файл или удалите его, чтобы запускаться без фильтров."
            ) from None
        return _from_source_url(source_url)
    assert isinstance(data, dict), f"{path}: ожидается объект JSON"
    if data.get("source_url") and (data.get("rubric") is None or data.get("filters") is None):
        return _from_source_url(str(data["source_url"]))

    rubric = data.get("rubric", config.DEFAULT_RUBRIC_ID)
    if not isinstance(rubric, int):
        raise SystemExit(f"{path}: поле rubric должно быть числом (id рубрики)")
    file_filters = data.get("filters") or {}
    assert isinstance(file_filters, dict), f"{path}: поле filters должно быть объектом"
    for key, value in file_filters.items():
        assert key not in RESERVED_KEYS, f"{path}: ключ {key} нельзя задавать в filters (рубрика — поле rubric)"
        assert isinstance(value, (int, str)), f"{path}: значение {key} должно быть числом или строкой"
    return {
        "rubric": rubric,
        "filters": dict(file_filters),
        "description": data.get("description", ""),
        "source_url": data.get("source_url"),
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
