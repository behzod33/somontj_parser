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
from urllib.parse import parse_qs, urlparse

from somontj import api, config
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


# Параметры ссылки сайта, которые переносятся в фильтр
URL_QUERY_FILTER_KEYS = ["price_min", "price_max", "q"]
# Языковые приставки в адресе сайта
URL_LANGUAGE_PREFIXES = {"tg", "ru"}


def url_value(text: str) -> int | str:
    """'10' → 10; остальное остаётся строкой."""
    return int(text) if text.isdigit() else text


def parse_url(url: str) -> tuple[list[str], dict[str, str]]:
    """Ссылка сайта → (части пути, параметры после '?')."""
    parsed = urlparse(url)
    if not parsed.netloc.endswith("somon.tj"):
        raise SystemExit(f"Это не ссылка somon.tj: {url}")
    segments = [segment for segment in parsed.path.split("/") if segment]
    if segments and segments[0] in URL_LANGUAGE_PREFIXES:
        segments = segments[1:]
    query = {key: values[0] for key, values in parse_qs(parsed.query).items() if values}
    return segments, query


def filters_from_url_parts(
    filter_segments: list[str],
    query: dict[str, str],
    cities_by_slug: dict[str, dict[str, Any]],
) -> tuple[Filters, list[str]]:
    """Части пути после рубрики и параметры ссылки → фильтры API. Возвращает (фильтры, пояснения).

    cities_by_slug — справочник городов {slug: {"id", "name"}}: из API или из dict_locations.
    """
    result: Filters = {}
    notes: list[str] = []
    for segment in filter_segments:
        if "---" in segment:
            field, value = segment.split("---", 1)
            result[f"attrs__{field}"] = url_value(value)
            continue
        city = cities_by_slug.get(segment)
        if city is None:
            raise SystemExit(f"Часть ссылки «{segment}» не похожа ни на характеристику, ни на город")
        result["city"] = city["id"]
        notes.append(f"{segment} → city={city['id']} ({city['name']})")

    for key, value in query.items():
        if key in URL_QUERY_FILTER_KEYS:
            result[key] = url_value(value)
        elif key in config.FILTER_URL_IGNORED_KEYS:  # служебные: saved_search, page … (settings.json)
            notes.append(f"параметр {key} пропущен (служебный)")
        else:
            notes.append(f"ВНИМАНИЕ: параметр {key}={value} неизвестен и пропущен — проверьте выборку")
    return result, notes


def _local_rubric_and_cities(segments: list[str]) -> tuple[int, int, dict[str, dict[str, Any]]] | None:
    """Рубрика ссылки и справочник городов из уже скачанной БД, без сети.

    Возвращает (id рубрики, сколько частей пути занимает рубрика, города) или None,
    если БД ещё нет или в ней нет нужных справочников.
    """
    if not config.DB_PATH.exists():
        return None
    connection = sqlite3.connect(f"file:{config.DB_PATH.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rubric_id = None
        rubric_length = 0
        for row in connection.execute("SELECT rubric_id, path FROM dict_rubrics WHERE path IS NOT NULL"):
            path_segments = [part for part in row["path"].split("/") if part]
            path_matches = segments[: len(path_segments)] == path_segments
            if path_matches and len(path_segments) > rubric_length:
                rubric_id = int(row["rubric_id"])
                rubric_length = len(path_segments)
        cities = {
            row["slug"]: {"id": int(row["city_id"]), "name": row["name"]}
            for row in connection.execute("SELECT city_id, name, slug FROM dict_locations WHERE slug IS NOT NULL")
        }
    except sqlite3.OperationalError:
        return None  # в БД ещё нет таблиц справочников
    finally:
        connection.close()
    if rubric_id is None or not cities:
        return None
    return rubric_id, rubric_length, cities


def filter_from_source_url(source_url: str) -> dict[str, Any]:
    """Рубрика и фильтры по ссылке сайта: по справочникам БД, а если их нет — через API сайта."""
    segments, query = parse_url(source_url)
    local = _local_rubric_and_cities(segments)
    if local is not None:
        rubric_id, rubric_length, cities = local
        print("  ссылка разобрана по справочникам БД (без обращения к сайту)")
    else:
        site_query = "&".join(f"{key}={value}" for key, value in query.items())
        site_page = api.get_site_listing("/".join(segments), site_query)
        rubric_id = int(site_page["rubric"]["id"])
        rubric_length = len(api.rubric_path(site_page["rubric"]).split("/"))
        cities = {location["slug"]: location for location in api.get_locations()}
        print("  ссылка разобрана через API сайта")
    result, notes = filters_from_url_parts(segments[rubric_length:], query, cities)
    for note in notes:
        print(f"    {note}")
    return {
        "rubric": rubric_id,
        "filters": result,
        "description": "восстановлено из ссылки сайта",
        "source_url": source_url,
    }


def _source_url_from_broken_json(path: Path) -> str | None:
    """Ищет source_url в файле, который не читается как JSON (например, лишняя запятая)."""
    text = path.read_text(encoding="utf-8")
    match = re.search(r'"source_url"\s*:\s*("(?:\\.|[^"\\])*")', text)
    if not match:
        return None
    value = json.loads(match.group(1))
    return value if isinstance(value, str) else None


def _missing_file_filter(path: Path) -> dict[str, Any]:
    """Файла фильтра нет. Фильтр по умолчанию восстанавливается из ссылки в settings.json.

    Любой другой файл, указанный явно, — ошибка: опечатка в имени не должна молча запускать
    скачивание всей рубрики без фильтров.
    """
    is_default_file = path.resolve() == config.DEFAULT_FILTERS_FILE.resolve()
    if not is_default_file:
        raise SystemExit(f"Нет файла фильтра {path}. Без фильтра: --no-filters-file")
    if not config.DEFAULT_FILTERS_URL:
        print(f"ВНИМАНИЕ: нет {path} и paths.default_filters_url — скачивание без фильтров")
        return {
            "rubric": config.DEFAULT_RUBRIC_ID,
            "filters": {},
            "description": "файла нет — без фильтров",
            "source_url": None,
        }
    print(f"ВНИМАНИЕ: нет {path} — фильтр восстанавливается из paths.default_filters_url (settings.json)")
    result = filter_from_source_url(config.DEFAULT_FILTERS_URL)
    result["description"] = "файла нет — восстановлено из ссылки в settings.json"
    return result


def load_filter_file(path: Path) -> dict[str, Any]:
    """Читает и проверяет JSON-файл фильтра. Возвращает {"rubric", "filters", "description", "source_url"}.

    Если в файле есть только source_url (без rubric или filters) или JSON испорчен, но source_url
    в нём читается, — рубрика и фильтры восстанавливаются из этой ссылки.
    """
    if not path.exists():
        return _missing_file_filter(path)
    try:
        data = load_json(path)
    except json.JSONDecodeError as error:
        source_url = _source_url_from_broken_json(path)
        if not source_url:
            raise SystemExit(f"{path}: некорректный JSON ({error}) и в нём нет source_url. Исправьте файл.") from None
        print(f"ВНИМАНИЕ: {path} — некорректный JSON ({error}); фильтр восстанавливается из source_url")
        return filter_from_source_url(source_url)
    if not isinstance(data, dict):
        raise SystemExit(f"{path}: ожидается объект JSON")
    has_only_url = data.get("source_url") and (data.get("rubric") is None or data.get("filters") is None)
    if has_only_url:
        print(f"{path}: нет rubric или filters — фильтр восстанавливается из source_url")
        return filter_from_source_url(str(data["source_url"]))

    rubric = data.get("rubric", config.DEFAULT_RUBRIC_ID)
    if not isinstance(rubric, int):
        raise SystemExit(f"{path}: поле rubric должно быть числом (id рубрики)")
    file_filters = data.get("filters") or {}
    if not isinstance(file_filters, dict):
        raise SystemExit(f"{path}: поле filters должно быть объектом")
    for key, value in file_filters.items():
        if key in RESERVED_KEYS:
            raise SystemExit(f"{path}: ключ {key} нельзя задавать в filters (рубрика — поле rubric)")
        if not isinstance(value, (int, str)):
            raise SystemExit(f"{path}: значение {key} должно быть числом или строкой")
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
