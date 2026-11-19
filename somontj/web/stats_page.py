"""Аналитика по текущей выборке (/stats): те же фильтры, что у списка.

Показывает, как данные сочетаются между собой: цены по числу комнат и районам, цена за м², распределение цен,
авторы с наибольшим числом объявлений, заполненность телефонов и фото.
"""

import sqlite3
from collections import Counter, defaultdict
from typing import Any

from somontj import config
from somontj.web import list_filters
from somontj.web.common import (
    esc,
    format_number,
    layout,
    median,
    query_string,
    select_ads_sql,
)

# Размеры таблиц и гистограммы — settings/settings.json, раздел web
TOP_DISTRICTS = int(config.WEB["top_districts"])
TOP_SELLERS = int(config.WEB["top_sellers"])
PRICE_BUCKETS = int(config.WEB["price_buckets"])


# Одно объявление в группе: price, area, filter_value (значение параметра адреса для ссылки на группу)
GroupItem = dict[str, Any]


def _group_table(groups: dict[str, list[GroupItem]], params: dict[str, str], param: str) -> str:
    """Таблица по группам: объявлений, цена мин / медиана / макс, медиана площади и цены за м²."""
    lines = []
    for name, items in groups.items():
        prices = [item["price"] for item in items if item["price"] is not None]
        areas = [item["area"] for item in items if item["area"]]
        per_meter = [item["price"] / item["area"] for item in items if item["price"] and item["area"]]
        filter_value = items[0]["filter_value"]
        link_name = esc(name)
        if filter_value is not None:
            link_name = f'<a href="/{query_string(params, **{param: filter_value, "page": None})}">{esc(name)}</a>'
        lines.append(
            f"<tr><td>{link_name}</td><td class='num'>{len(items)}</td>"
            f"<td class='num'>{format_number(min(prices) if prices else None)}</td>"
            f"<td class='num'><b>{format_number(median(prices))}</b></td>"
            f"<td class='num'>{format_number(max(prices) if prices else None)}</td>"
            f"<td class='num'>{format_number(median(areas))}</td>"
            f"<td class='num'>{format_number(median(per_meter))}</td></tr>",
        )
    titles = ["", "Объявлений", "Цена мин", "Медиана", "Цена макс", "Площадь, м²", "Цена за м²"]
    header = "".join(f"<th class='{'num' if index else ''}'>{title}</th>" for index, title in enumerate(titles))
    return f'<div class="table-wrap"><table><tr>{header}</tr>{"".join(lines)}</table></div>'


def _price_histogram(prices: list[int]) -> str:
    """Распределение цен по равным интервалам."""
    if len(prices) < 2:
        return '<span class="muted">мало данных</span>'
    low, high = min(prices), max(prices)
    step = max(round((high - low) / PRICE_BUCKETS, -2), 100)
    counts: dict[int, int] = defaultdict(int)
    for price in prices:
        counts[int((price - low) // step)] += 1
    biggest = max(counts.values())
    rows = []
    for bucket in range(int((high - low) // step) + 1):
        start = low + bucket * step
        width = counts[bucket] / biggest * 100
        rows.append(
            f'<div class="bar-row"><span>{format_number(start)}–{format_number(start + step - 1)}</span>'
            f'<div class="bar" style="width:{width:.0f}%"></div><span class="num">{counts[bucket]}</span></div>',
        )
    return "".join(rows)


def stats_page(connection: sqlite3.Connection, params: dict[str, str]) -> str:
    where, values = list_filters.where(params)
    rows = connection.execute(select_ads_sql(where, "a.ad_id"), values).fetchall()

    # Площадь — очищенная (ads.area_m2): неправдоподобные значения (0 м², 9000 м²) в расчёт не идут
    items = [{"row": row, "price": row["price"], "area": row["area_m2"]} for row in rows]

    by_rooms: dict[str, list[GroupItem]] = defaultdict(list)
    by_admin: dict[str, list[GroupItem]] = defaultdict(list)
    by_district: dict[str, list[GroupItem]] = defaultdict(list)
    for item in items:
        row = item["row"]
        room_item = {"price": item["price"], "area": item["area"], "filter_value": row["subrubric_id"]}
        by_rooms[row["subrubric_name"] or "без подрубрики"].append(room_item)
        admin_item = {"price": item["price"], "area": item["area"], "filter_value": row["district_admin"]}
        by_admin[row["district_admin"] or "не определён"].append(admin_item)
        if row["district"]:
            district_item = {"price": item["price"], "area": item["area"], "filter_value": row["district"]}
            by_district[row["district"]].append(district_item)
    rooms_sorted = dict(sorted(by_rooms.items()))
    admin_sorted = dict(sorted(by_admin.items(), key=lambda pair: (pair[0] == "не определён", pair[0])))
    districts_sorted = dict(sorted(by_district.items(), key=lambda pair: -len(pair[1]))[:TOP_DISTRICTS])

    ads_per_seller = Counter(row["seller_id"] for row in rows)
    seller_names = {row["seller_id"]: row["seller_name"] for row in rows}
    seller_has_phone = {row["seller_id"]: bool(row["phone_any"]) for row in rows}
    seller_rows = "".join(
        f'<tr><td><a href="/seller?id={seller_id}">{esc(seller_names[seller_id] or seller_id)}</a></td>'
        f"<td class='num'>{count}</td><td>{'✓' if seller_has_phone[seller_id] else '—'}</td></tr>"
        for seller_id, count in ads_per_seller.most_common(TOP_SELLERS)
    )

    prices = [item["price"] for item in items if item["price"] is not None]
    areas = [item["area"] for item in items if item["area"]]
    per_meter = [item["price"] / item["area"] for item in items if item["price"] and item["area"]]
    total = len(rows)
    with_phone = sum(1 for row in rows if row["phone_any"])
    with_photos = sum(1 for row in rows if row["photos_downloaded"])

    def share(count: int) -> str:
        return f"{count} ({count / total * 100:.0f}%)" if total else "0"

    kpis = [
        ("Объявлений", str(total)),
        ("Медианная цена", format_number(median(prices))),
        ("Медианная площадь, м²", format_number(median(areas))),
        ("Медиана цены за м²", format_number(median(per_meter))),
        ("Авторов", str(len(ads_per_seller))),
        ("С телефоном", share(with_phone)),
        ("Со скачанными фото", share(with_photos)),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="muted">{label}</div><div class="value">{value}</div></div>'
        for label, value in kpis
    )

    body = f"""
{list_filters.filters_form(connection, params, action="/stats")}
<div class="toolbar"><h1>Аналитика выборки</h1>
  <a class="btn light" href="/{query_string(params)}">Открыть эти объявления списком</a></div>
<div class="kpis" style="margin-bottom:14px">{kpi_html}</div>
<div class="box"><h2>По числу комнат</h2>{_group_table(rooms_sorted, params, "subrubric")}</div>
<div class="box"><h2>По районам города</h2>
  <p class="muted">Район определён по справочнику settings/districts.json: название района в объявлении,
  «р-н …» в описании или ориентир. «Не определён» — ориентир, район которого неизвестен.</p>
  {_group_table(admin_sorted, params, "district_admin")}</div>
<div class="box"><h2>По ориентирам из поля «Район» (топ {TOP_DISTRICTS})</h2>
  {_group_table(districts_sorted, params, "district")}</div>
<div class="box"><h2>Распределение цен</h2>{_price_histogram(prices)}</div>
<div class="box"><h2>Авторы с наибольшим числом объявлений в выборке</h2>
  <table><tr><th>Автор</th><th class="num">Объявлений</th><th>Телефон</th></tr>{seller_rows}</table></div>"""
    return layout("Аналитика", body, active="/stats", search=params.get("q", ""))
