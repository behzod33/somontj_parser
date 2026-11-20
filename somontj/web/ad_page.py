"""Страница объявления (/ad?id=): галерея, факты, телефон, автор, качество данных, похожие объявления."""

import json
import sqlite3

from somontj import changes, config
from somontj.web.common import (
    UNITS,
    ad_cards_grid,
    esc,
    fields_table,
    format_local,
    format_number,
    format_price,
    layout,
    phone_links,
    photo_url,
    pretty_json,
    select_ads_sql,
    stars,
    time_ago,
)

SIMILAR_LIMIT = int(config.WEB["similar_limit"])  # похожих и других объявлений автора (settings.json)

# Почему координаты не точные (ads.coords_status)
COORDS_PROBLEM = {
    "city_center": "координат нет: сайт поставил центр города (заглушка)",
    "shared_point": "координат нет: сайт поставил общую точку многих авторов (заглушка)",
}


def _gallery(photos: list[sqlite3.Row]) -> str:
    """Большое фото, стрелки (и клавиши ← →), миниатюры."""
    if not photos:
        return '<div class="box muted">Фото не скачаны (scripts.download_photos)</div>'
    urls = [photo_url(photo["file_path"]) for photo in photos]
    thumbs = "".join(
        f'<img src="{esc(url)}" data-index="{index}" class="{"active" if index == 0 else ""}" loading="lazy" alt="">'
        for index, url in enumerate(urls)
    )
    urls_json = json.dumps(urls).replace("</", "<\\/")
    return f"""
<div class="gallery-main">
  <img id="main-photo" src="{esc(urls[0])}" alt="">
  <button class="prev" onclick="showPhoto(current - 1)">‹</button>
  <button class="next" onclick="showPhoto(current + 1)">›</button>
  <span class="counter" id="photo-counter">1 / {len(urls)}</span>
</div>
<div class="thumbs" id="thumbs">{thumbs}</div>
<script>
const photos = {urls_json};
let current = 0;
function showPhoto(index) {{
  current = (index + photos.length) % photos.length;
  document.getElementById('main-photo').src = photos[current];
  document.getElementById('photo-counter').textContent = (current + 1) + ' / ' + photos.length;
  document.querySelectorAll('#thumbs img').forEach((img, i) => img.classList.toggle('active', i === current));
}}
document.getElementById('thumbs').addEventListener('click', event => {{
  if (event.target.dataset.index !== undefined) showPhoto(Number(event.target.dataset.index));
}});
document.addEventListener('keydown', event => {{
  if (event.key === 'ArrowLeft') showPhoto(current - 1);
  if (event.key === 'ArrowRight') showPhoto(current + 1);
}});
document.getElementById('main-photo').addEventListener('click', () => window.open(photos[current], '_blank'));
</script>"""


def _quality(ad: sqlite3.Row, phone: str | None, undecoded: int) -> str:
    """Качество данных объявления: что загружено, что нет."""
    checks = [
        (ad["has_card"], "подробная карточка загружена", "нет подробной карточки"),
        (
            ad["photos_downloaded"] == ad["photos_count"],
            f"фото скачаны все ({ad['photos_downloaded']})",
            f"фото скачаны {ad['photos_downloaded']} из {ad['photos_count']}",
        ),
        (phone is not None, "телефон есть", "телефона нет"),
        (
            ad["coords_is_exact"] == 1,
            "координаты — точка автора",
            COORDS_PROBLEM.get(ad["coords_status"], "нет координат"),
        ),
        (undecoded == 0, "все коды характеристик расшифрованы", f"нерасшифрованных кодов: {undecoded}"),
        (ad["description"] is not None, "описание есть", "описания нет"),
        (ad["quality_issues"] is None, "площадь и цена правдоподобны", f"под вопросом: {ad['quality_issues']}"),
        (ad["removed_at"] is None, "объявление на сайте", f"снято с сайта {ad['removed_at']}"),
    ]
    badges = "".join(
        f'<span class="badge {"ok" if passed else "warn"}">{"✓" if passed else "!"} {esc(ok if passed else bad)}</span>'
        for passed, ok, bad in checks
    )
    district_note = ""
    if ad["district_raw"] and ad["district_raw"] != ad["district"]:
        district_note = (
            f'<div class="muted">Район: автор написал «{esc(ad["district_raw"])}» '
            f'→ после очистки «{esc(ad["district"])}»</div>'
        )
    admin_note = ""
    if ad["district_admin_source"]:
        admin_note = (
            f'<div class="muted">Район города: {esc(ad["district_admin"] or "не определён")} '
            f'(правило: {esc(ad["district_admin_source"])}, справочник settings/districts.json)</div>'
        )
    seen = f"Впервые увиден {esc(ad['first_seen_at'])}, последний раз {esc(ad['last_seen_at'])}"
    return (
        f'<div class="box"><h3>Качество данных</h3>{badges}{district_note}{admin_note}'
        f'<div class="muted">{seen}</div></div>'
    )


def _side(ad: sqlite3.Row, seller: sqlite3.Row | None, phone: str | None, attributes: list[sqlite3.Row]) -> str:
    """Правая колонка: цена, факты, телефон, автор."""
    facts = [
        ("Комнат", ad["subrubric_name"]),
        ("Город", ad["city_name"]),
        ("Район города", ad["district_admin"]),
        ("Ориентир (автор)", ad["district"]),
    ]
    for attribute in attributes:
        unit = UNITS.get(attribute["attr_key"])
        value = f"{attribute['value_text']} {unit}" if unit and attribute["value_text"] else attribute["value_text"]
        facts.append((attribute["attr_label"] or attribute["attr_key"], value))
    timezone_name = config.WEB["timezone_name"]
    facts += [
        (f"Опубликовано ({timezone_name})", f"{format_local(ad['created_at'])} · {time_ago(ad['created_at'])}"),
        (f"Поднято ({timezone_name})", f"{format_local(ad['raised_at'])} · {time_ago(ad['raised_at'])}"),
        ("Просмотров", format_number(ad["hit_count"])),
        ("Показов телефона", format_number(ad["phone_hit_count"])),
    ]
    facts_html = "".join(
        f"<div>{esc(label)}</div><div>{esc(value)}</div>" for label, value in facts if value not in (None, "", "—")
    )

    seller_html = '<span class="muted">автора нет в таблице sellers</span>'
    if seller is not None:
        rating = ""
        if seller["reviews_count"]:
            rating = f'<div>{stars(seller["rating_average"])} · отзывов: {seller["reviews_count"]}</div>'
        kind = ""
        if seller["seller_kind"]:
            kind = (
                f'<div><span class="badge">{esc(seller["seller_kind"])}</span> '
                f'<span class="muted">{esc(seller["seller_kind_reason"])} (оценка по признакам)</span></div>'
            )
        seller_html = (
            f'<a href="/seller?id={seller["seller_id"]}"><b>{esc(seller["name"])}</b></a>'
            f'<div class="muted">{esc(seller["company_name"] or "")} {esc(seller["account_type"] or "частное лицо")}'
            f' · объявлений на сайте: {esc(seller["ads_count"])} · {esc(seller["posting_since"] or "")}</div>'
            f"{kind}{rating}"
        )

    price_history = ""
    if ad["price_change_pct"]:
        arrow = "↓" if ad["price_change_pct"] < 0 else "↑"
        price_history = (
            f'<div class="muted">была {format_price(ad["price_first"], ad["currency"])} · {arrow} '
            f'{abs(ad["price_change_pct"]):.0f}% · изменена {format_local(ad["price_changed_at"])}</div>'
        )

    map_link = ""
    if ad["latitude"] is not None and ad["coords_is_exact"] == 1:
        map_link = (
            f'<a href="https://www.openstreetmap.org/?mlat={ad["latitude"]}&mlon={ad["longitude"]}#map=17/'
            f'{ad["latitude"]}/{ad["longitude"]}" target="_blank">на карте ↗</a> · '
        )
    return f"""
<div class="ad-side">
  <div class="box">
    <div class="price">{format_price(ad["price"], ad["currency"])}</div>
    {price_history}
    <div class="muted">{esc(ad["price_description"] or "")}</div>
    <div style="margin:10px 0">{phone_links(phone)}</div>
    {seller_html}
  </div>
  <div class="box"><div class="kv">{facts_html}</div>
    <div style="margin-top:8px">{map_link}<a href="{esc(ad["url"])}" target="_blank">открыть на somon.tj ↗</a></div>
  </div>
</div>"""


def ad_page(connection: sqlite3.Connection, ad_id: int) -> str | None:
    ad = connection.execute("SELECT * FROM ads WHERE ad_id = ?", (ad_id,)).fetchone()
    if ad is None:
        return None
    photos = connection.execute("SELECT * FROM photos WHERE ad_id = ? ORDER BY position", (ad_id,)).fetchall()
    attributes = connection.execute(
        "SELECT * FROM ad_attributes WHERE ad_id = ? AND attr_key != 'attrs__district' ORDER BY attr_label",
        (ad_id,),
    ).fetchall()
    seller = connection.execute("SELECT * FROM sellers WHERE seller_id = ?", (ad["seller_id"],)).fetchone()
    raw = connection.execute("SELECT listing_json, card_json FROM raw_ads WHERE ad_id = ?", (ad_id,)).fetchone()
    phone = ad["phone"] or (seller["phone"] if seller is not None else None)
    undecoded = sum(1 for attribute in attributes if attribute["value_text"] is None)

    previous_id = connection.execute("SELECT MAX(ad_id) FROM ads WHERE ad_id < ?", (ad_id,)).fetchone()[0]
    next_id = connection.execute("SELECT MIN(ad_id) FROM ads WHERE ad_id > ?", (ad_id,)).fetchone()[0]
    previous_link = f'<a href="/ad?id={previous_id}">← предыдущее</a>' if previous_id else ""
    next_link = f'<a href="/ad?id={next_id}">следующее →</a>' if next_id else ""
    navigation = (
        f'<div class="nav-links"><span>{previous_link}</span><a href="/">к списку</a><span>{next_link}</span></div>'
    )

    seller_ads = connection.execute(
        select_ads_sql("a.seller_id = ? AND a.ad_id != ?", "a.created_at DESC") + f" LIMIT {SIMILAR_LIMIT}",
        (ad["seller_id"], ad_id),
    ).fetchall()
    similar_condition = "a.subrubric_id IS ? AND a.ad_id != ? AND a.removed_at IS NULL AND a.price IS NOT NULL"
    similar_values: list[object] = [ad["subrubric_id"], ad_id]
    if ad["district"]:
        similar_condition += " AND a.district = ?"
        similar_values.append(ad["district"])
    else:
        similar_condition += " AND a.city_id IS ?"
        similar_values.append(ad["city_id"])
    similar = connection.execute(
        select_ads_sql(similar_condition, "ABS(a.price - ?)") + f" LIMIT {SIMILAR_LIMIT}",
        [*similar_values, ad["price"] or 0],
    ).fetchall()

    changes_rows = connection.execute(
        "SELECT * FROM raw_ad_changes WHERE ad_id = ? ORDER BY changed_at DESC",
        (ad_id,),
    ).fetchall()
    changes_block = ""
    if changes_rows:
        change_lines = "".join(
            f"<tr><td>{esc(format_local(change['changed_at']))}</td>"
            f"<td>{esc(changes.describe_change(change['field'], change['old_value'], change['new_value']))}</td></tr>"
            for change in changes_rows
        )
        changes_block = (
            f'<div class="box"><h3>История изменений ({len(changes_rows)})</h3><table>{change_lines}</table></div>'
        )

    duplicates_block = ""
    if ad["duplicate_group"]:
        duplicate_ads = connection.execute(
            select_ads_sql("a.duplicate_group = ? AND a.ad_id != ?", "a.last_activity_at DESC"),
            (ad["duplicate_group"], ad_id),
        ).fetchall()
        duplicates_block = (
            f'<div class="box"><h3>Эта квартира в других объявлениях — {len(duplicate_ads)} '
            f'(авторов: {ad["duplicate_sellers"]}) '
            f'<a class="muted" href="/apartments?group={ad["duplicate_group"]}">сравнить →</a></h3>'
            f'<p class="muted">Чем связаны: {esc(ad["duplicate_reason"])}</p>'
            f"{ad_cards_grid(connection, duplicate_ads)}</div>"
        )

    seller_more = ""
    if seller_ads:
        seller_more = (
            f'<div class="box"><h3>Другие объявления автора '
            f'<a class="muted" href="/?seller={ad["seller_id"]}">все в БД →</a></h3>'
            f"{ad_cards_grid(connection, seller_ads)}</div>"
        )
    similar_block = ""
    if similar:
        where_text = f"район «{esc(ad['district'])}»" if ad["district"] else f"город {esc(ad['city_name'])}"
        similar_block = (
            f'<div class="box"><h3>Похожие: {esc(ad["subrubric_name"])}, {where_text}, близкая цена</h3>'
            f"{ad_cards_grid(connection, similar)}</div>"
        )

    code_rows = "".join(
        f"<tr><td>{esc(attribute['attr_key'])}</td><td>{esc(attribute['value_raw'])}</td>"
        f"<td>{esc(attribute['value_text'])}</td></tr>"
        for attribute in attributes
    )
    listing_json = pretty_json(raw["listing_json"] if raw else None)
    card_json = pretty_json(raw["card_json"] if raw else None)
    description = esc(ad["description"])

    body = f"""
{navigation}
<h1>{esc(ad["title"])}</h1>
<div class="ad-layout">
  <div>
    {_gallery(photos)}
    <div class="box" style="margin-top:14px"><h3>Описание</h3><div class="description">{description}</div></div>
    {_quality(ad, phone, undecoded)}
  </div>
  {_side(ad, seller, phone, attributes)}
</div>
{changes_block}
{duplicates_block}
{seller_more}
{similar_block}
<div class="box"><h3>Технические данные</h3>
  <details><summary>Все поля таблицы ads</summary>{fields_table(ad, {"description"})}</details>
  <details><summary>Характеристики: код → расшифровка</summary><table>{code_rows}</table></details>
  <details><summary>Сырой ответ сайта: список (listing_json)</summary>{listing_json}</details>
  <details><summary>Сырой ответ сайта: карточка (card_json)</summary>{card_json}</details>
</div>"""
    return layout(ad["title"] or f"Объявление {ad_id}", body)
