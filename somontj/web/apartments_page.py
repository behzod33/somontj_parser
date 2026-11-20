"""Одна квартира (/apartments): объявления одной квартиры рядом — у разных авторов, с разной ценой.

Группы собирает build_clean (ads.duplicate_*): похожие фото, одинаковое описание или одинаковый файл фото.
По умолчанию показаны группы с разными авторами; ?all=1 — все группы; ?group=<номер> — одна группа.

Превью фото берутся с сайта (адреса из raw_ads): скачанных фото у большинства объявлений нет,
а сравнивать квартиры без фото неудобно.
"""

import json
import sqlite3

from somontj import config
from somontj.web.common import esc, format_local, format_number, format_price, layout, query_string, select_ads_sql

GROUPS_PER_PAGE = int(config.WEB["apartments_per_page"])  # групп на странице (settings.json)
THUMBS_PER_AD = int(config.WEB["apartment_thumbs"])  # сколько превью фото показать у объявления


def _thumbs(connection: sqlite3.Connection, ad_id: int) -> str:
    """Первые превью фото объявления с сайта (без планировок)."""
    row = connection.execute("SELECT listing_json FROM raw_ads WHERE ad_id = ?", (ad_id,)).fetchone()
    if row is None:
        return ""
    images = [image for image in json.loads(row["listing_json"]).get("images") or [] if not image.get("is_flatplan")]
    return "".join(
        f'<img src="{esc(image["url"])}" loading="lazy" alt="" '
        'style="width:72px;height:54px;object-fit:cover;border-radius:4px;margin:0 3px 3px 0">'
        for image in images[:THUMBS_PER_AD]
    )


def _group_box(connection: sqlite3.Connection, group_id: int) -> str:
    """Одна квартира: общие данные и таблица её объявлений."""
    ads = connection.execute(
        select_ads_sql("a.duplicate_group = ?", "a.price IS NULL, a.price, a.created_at"),
        (group_id,),
    ).fetchall()
    if not ads:
        return ""
    first = ads[0]
    prices = [ad["price"] for ad in ads if ad["price"] is not None]
    price_range = f"{format_number(min(prices))} – {format_number(max(prices))} c." if prices else "цены нет"
    facts = [
        f"{first['rooms']}-комн." if first["rooms"] else "",
        f"{format_number(first['area_m2'])} м²" if first["area_m2"] else "",
        f"этаж {first['floor']}" if first["floor"] is not None else "",
        esc(first["district_admin"] or first["district"] or ""),
    ]
    lines = []
    for ad in ads:
        removed = ' <span class="badge bad">снято</span>' if ad["removed_at"] else ""
        seller = (
            f'<a href="/seller?id={ad["seller_id"]}">{esc(ad["seller_name"] or "автор")}</a>'
            f'<div class="muted">{esc(ad["seller_kind"] or "")}</div>'
        )
        lines.append(
            "<tr>"
            f"<td>{_thumbs(connection, ad['ad_id'])}</td>"
            f'<td><a href="/ad?id={ad["ad_id"]}">{esc(ad["title"])}</a>{removed}'
            f'<div class="muted">{esc(ad["description"] or "")[:160]}</div></td>'
            f"<td>{seller}</td>"
            f'<td class="num">{format_price(ad["price"], ad["currency"])}</td>'
            f'<td>{format_local(ad["created_at"])}</td>'
            f'<td><a href="{esc(ad["url"])}" target="_blank">сайт ↗</a></td>'
            "</tr>"
        )
    return f"""
<div class="box">
  <h3><a href="/apartments?group={group_id}">Квартира №{group_id}</a>:
      {len(ads)} объявл., авторов {first["duplicate_sellers"]} · цена {price_range}</h3>
  <p class="muted">{" · ".join(fact for fact in facts if fact)} · чем связаны: {esc(first["duplicate_reason"])}</p>
  <div class="table-wrap"><table>
    <tr><th>Фото</th><th>Объявление</th><th>Автор</th><th class="num">Цена</th><th>Опубликовано</th><th></th></tr>
    {"".join(lines)}
  </table></div>
</div>"""


def _pager(params: dict[str, str], page: int, pages_total: int) -> str:
    """Ссылки «назад / вперёд» между страницами групп."""
    if pages_total <= 1:
        return ""
    previous = f'<a href="/apartments{query_string(params, page=page - 1)}">← назад</a>' if page > 1 else ""
    following = (
        f'<a href="/apartments{query_string(params, page=page + 1)}">вперёд →</a>' if page < pages_total else ""
    )
    return f'<div class="pager">{previous}<span class="current">{page} из {pages_total}</span>{following}</div>'


def apartments_page(connection: sqlite3.Connection, params: dict[str, str]) -> str:
    if params.get("group"):
        group_id = int(params["group"])
        body = _group_box(connection, group_id) or '<p class="muted">Такой группы нет</p>'
        back = '<p><a href="/apartments">← все квартиры</a></p>'
        return layout(f"Квартира №{group_id}", back + body, active="/apartments")

    show_all = params.get("all") == "1"
    having = "" if show_all else "HAVING COUNT(DISTINCT seller_id) > 1"
    groups_total = connection.execute(
        f"SELECT COUNT(*) FROM (SELECT duplicate_group FROM ads WHERE duplicate_group IS NOT NULL "
        f"GROUP BY duplicate_group {having})",
    ).fetchone()[0]
    pages_total = max(1, -(-groups_total // GROUPS_PER_PAGE))
    page = min(max(int(params.get("page", "1")), 1), pages_total)
    group_ids = [
        row[0]
        for row in connection.execute(
            f"""
            SELECT duplicate_group FROM ads WHERE duplicate_group IS NOT NULL
            GROUP BY duplicate_group {having}
            ORDER BY COUNT(DISTINCT seller_id) DESC, COUNT(*) DESC, duplicate_group
            LIMIT ? OFFSET ?
            """,
            (GROUPS_PER_PAGE, (page - 1) * GROUPS_PER_PAGE),
        )
    ]

    switch = (
        '<a href="/apartments">только с разными авторами</a>'
        if show_all
        else '<a href="/apartments?all=1">все группы, и у одного автора</a>'
    )
    intro = f"""
<div class="box">
  <h1>Одна квартира в разных объявлениях</h1>
  <p>Групп: <b>{groups_total}</b> · {switch}</p>
  <p class="muted">Связь: похожие фото (отпечатки — scripts.photo_hashes), одинаковое описание или одинаковый
  файл фото; число комнат должно совпадать. Это оценка по признакам — проверяйте по фото.</p>
</div>"""
    boxes = "".join(_group_box(connection, group_id) for group_id in group_ids)
    body = intro + (boxes or '<p class="muted">Групп нет</p>') + _pager(params, page, pages_total)
    return layout("Одна квартира", body, active="/apartments")
