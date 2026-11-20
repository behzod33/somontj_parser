"""Список объявлений (/) в виде карточек или таблицы и выгрузка текущей выборки в CSV (/export.csv)."""

import csv
import io
import sqlite3

from somontj import config
from somontj.web import list_filters
from somontj.web import history
from somontj.web.common import (
    activity_text,
    ad_cards_grid,
    esc,
    format_local,
    facts_line,
    format_price,
    layout,
    load_attributes,
    query_string,
    select_ads_sql,
)

PAGE_SIZE = int(config.WEB["page_size"])  # объявлений на странице (settings.json, web.page_size)

# Подписи параметров для строки «выбранные фильтры»
PARAM_LABELS = {
    "subrubric": "подрубрика",
    "city": "город",
    "district_admin": "район города",
    "price_min": "цена от",
    "price_max": "цена до",
    "rooms_min": "комнат от",
    "rooms_max": "комнат до",
    "floor_min": "этаж от",
    "floor_max": "этаж до",
    "fresh_days": "свежие, дней",
    "date_from": "активность с",
    "date_to": "активность по",
    "area_min": "площадь от",
    "area_max": "площадь до",
    "district": "район",
    "q": "текст",
    "seller": "автор",
    "with_photos": "есть фото",
    "with_phone": "есть телефон",
    "exact_coords": "точные координаты",
    "price_dropped": "цена снижалась",
    "hide_duplicates": "одна квартира — одно объявление",
    "seller_kind": "автор",
    "duplicate_group": "одна квартира, группа",
    "active": "только на сайте",
    "problem": "проблема",
}


def _active_filters(params: dict[str, str]) -> str:
    """Выбранные фильтры с крестиком «убрать»."""
    chips = []
    for name, value in params.items():
        is_filter = name in PARAM_LABELS or name.startswith(list_filters.ATTR_PARAM_PREFIX)
        if not is_filter or not value:
            continue
        label = PARAM_LABELS.get(name, name.removeprefix(list_filters.ATTR_PARAM_PREFIX))
        if name == "problem":
            value = list_filters.PROBLEMS.get(value, (value, ""))[0]
        shown = label if value == "1" else f"{label}: {value}"
        chips.append(f'<a class="badge" href="/{list_filters.reset_link(params, name)}">{esc(shown)} ✕</a>')
    return f'<div class="chips">{"".join(chips)}</div>' if chips else ""


def _pager(params: dict[str, str], page: int, pages_total: int) -> str:
    """Номера страниц: первая, последняя и соседние с текущей."""
    if pages_total <= 1:
        return ""
    shown = sorted({1, pages_total, *range(max(page - 2, 1), min(page + 2, pages_total) + 1)})
    items = []
    previous = 0
    for number in shown:
        if number - previous > 1:
            items.append("<span>…</span>")
        if number == page:
            items.append(f'<span class="current">{number}</span>')
        else:
            items.append(f'<a href="/{query_string(params, page=number)}">{number}</a>')
        previous = number
    return f'<div class="pager">{"".join(items)}</div>'


def _table(connection: sqlite3.Connection, rows: list[sqlite3.Row]) -> str:
    """Таблица: всё главное по объявлению в одну строку — удобно сверять данные."""
    attributes = load_attributes(connection, [row["ad_id"] for row in rows])
    lines = []
    for row in rows:
        photo = ""
        if row["main_photo"]:
            photo = f'<img src="/{esc(row["main_photo"])}" style="height:48px;border-radius:4px" alt="">'
        seller = f'<a href="/seller?id={row["seller_id"]}">{esc(row["seller_name"] or row["seller_id"])}</a>'
        lines.append(
            f'<tr><td>{photo}</td><td><a href="/ad?id={row["ad_id"]}">{esc(row["title"])}</a>'
            f'<div class="muted">id {row["ad_id"]} · {esc(activity_text(row))}</div></td>'
            f'<td class="num">{format_price(row["price"], row["currency"])}</td>'
            f"<td>{esc(row['subrubric_name'])}</td><td>{facts_line(attributes[row['ad_id']])}</td>"
            f"<td>{esc(row['city_name'])} <b>{esc(row['district_admin'] or '')}</b>"
            f"<div class='muted'>{esc(row['district'])}</div></td>"
            f"<td>{seller}</td><td style='white-space:nowrap'>{esc(row['phone_any'] or '—')}</td>"
            f"<td class='num'>{row['photos_downloaded']}/{row['photos_count']}</td></tr>",
        )
    header = "".join(
        f"<th>{title}</th>"
        for title in ["", "Объявление", "Цена", "Комнат", "Характеристики", "Город, район", "Автор", "Телефон", "Фото"]
    )
    return f'<div class="box table-wrap"><table><tr>{header}</tr>{"".join(lines)}</table></div>'


def ads_list_page(connection: sqlite3.Connection, params: dict[str, str]) -> str:
    where, values = list_filters.where(params)
    page = max(int(params.get("page") or 1), 1)
    total = connection.execute(f"SELECT COUNT(*) FROM ads a WHERE {where}", values).fetchone()[0]
    rows = connection.execute(
        select_ads_sql(where, list_filters.order_by(params)) + " LIMIT ? OFFSET ?",
        [*values, PAGE_SIZE, (page - 1) * PAGE_SIZE],
    ).fetchall()
    pages_total = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)

    is_table = params.get("view") == "table"
    cards_url = "/" + query_string(params, view=None, page=None)
    table_url = "/" + query_string(params, view="table", page=None)
    view_switch = (
        f'<a class="btn {"light" if is_table else ""}" href="{cards_url}">Карточки</a> '
        f'<a class="btn {"" if is_table else "light"}" href="{table_url}">Таблица</a>'
    )
    export_link = f'<a class="btn light" href="/export.csv{query_string(params, page=None, view=None)}">Скачать CSV</a>'
    stats_link = f'<a class="btn light" href="/stats{query_string(params, page=None, view=None)}">Аналитика выборки</a>'
    content = _table(connection, rows) if is_table else ad_cards_grid(connection, rows)

    # Открыли список без фильтров — предлагаем вернуться к последнему поиску
    last_search_block = ""
    last = history.last_search("/") if not history.search_query(params) else None
    if last is not None:
        last_search_block = (
            f'<div class="box">Последний поиск ({esc(format_local(last["last_at"]))}): '
            f'<a href="/?{esc(last["query"])}">открыть снова</a> · <a href="/history">вся история</a></div>'
        )

    body = f"""
{last_search_block}
{list_filters.filters_form(connection, params)}
<div class="toolbar">
  <div><b>Найдено: {total}</b> {_active_filters(params)}</div>
  <div>{view_switch} {stats_link} {export_link}</div>
</div>
{content}
{_pager(params, page, pages_total)}"""
    return layout("Объявления", body, active="/", search=params.get("q", ""))


# Колонки выгрузки CSV (имена полей ads и вычисляемых seller_name, phone_any); характеристики добавляются отдельно
CSV_COLUMNS = [
    "ad_id", "url", "title", "price", "currency", "subrubric_name", "rooms", "area_m2", "floor", "price_per_m2",
    "quality_issues", "description_has_tajik", "city_name", "district_admin",
    "district_admin_source", "district", "district_raw",
    "latitude", "longitude", "coords_status", "coords_is_exact", "coords_shared_sellers",
    "created_at", "raised_at", "last_activity_at",
    "price_first", "price_change_pct", "price_changes", "price_changed_at", "changes_count",
    "duplicate_group", "duplicate_count", "duplicate_sellers", "duplicate_reason",
    "seller_id", "seller_name", "seller_kind",
    "phone_any", "photos_count", "photos_downloaded", "photos_dir", "removed_at",
]


def export_csv(connection: sqlite3.Connection, params: dict[str, str]) -> bytes:
    """Текущая выборка в CSV (UTF-8 с BOM — открывается в Excel). Характеристики — отдельными колонками.

    Даты created_at, raised_at, last_activity_at — в UTC (как в БД).
    """
    where, values = list_filters.where(params)
    rows = connection.execute(select_ads_sql(where, list_filters.order_by(params)), values).fetchall()
    attributes = load_attributes(connection, [row["ad_id"] for row in rows])
    # Район уже есть в колонках district / district_raw
    attribute_keys = sorted(
        {key for ad_attributes in attributes.values() for key in ad_attributes if key != "attrs__district"},
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    labels = {}
    for ad_attributes in attributes.values():
        for key, attribute in ad_attributes.items():
            labels[key] = attribute["attr_label"] or key
    writer.writerow(CSV_COLUMNS + [labels[key] for key in attribute_keys] + ["description"])
    for row in rows:
        ad_attributes = attributes[row["ad_id"]]
        attribute_values = [ad_attributes[key]["value_text"] if key in ad_attributes else "" for key in attribute_keys]
        writer.writerow([row[column] for column in CSV_COLUMNS] + attribute_values + [row["description"]])
    return buffer.getvalue().encode("utf-8-sig")
