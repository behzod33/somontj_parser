"""Страница автора (/seller?id=): контакты, рейтинг, отзывы, объявления в БД."""

import sqlite3

from somontj.web.common import (
    ad_cards_grid,
    esc,
    fields_table,
    format_price,
    layout,
    median,
    phone_links,
    pretty_json,
    select_ads_sql,
    stars,
)


def _reviews(reviews: list[sqlite3.Row]) -> str:
    if not reviews:
        return '<span class="muted">Отзывов в БД нет</span>'
    items = []
    for review in reviews:
        reply = ""
        if review["seller_reply"]:
            reply = f'<div style="margin-top:4px"><b>Ответ продавца:</b> {esc(review["seller_reply"])}</div>'
        items.append(
            f'<div style="border-bottom:1px solid var(--line);padding:8px 0">'
            f'{stars(review["rating"])} <b>{esc(review["author_name"])}</b> '
            f'<span class="muted">{esc(review["created_at"])} · {esc(review["deal_status"])}</span>'
            f"<div>{esc(review['comment'] or '')}</div>"
            f'<div class="muted">{esc(review["reasons"] or "")}'
            f'{" · объявление: " + esc(review["advert_title"]) if review["advert_title"] else ""}</div>{reply}</div>',
        )
    return "".join(items)


def seller_page(connection: sqlite3.Connection, seller_id: int) -> str | None:
    seller = connection.execute("SELECT * FROM sellers WHERE seller_id = ?", (seller_id,)).fetchone()
    if seller is None:
        return None
    ads = connection.execute(select_ads_sql("a.seller_id = ?", "a.created_at DESC"), (seller_id,)).fetchall()
    reviews = connection.execute(
        "SELECT * FROM seller_reviews WHERE seller_id = ? ORDER BY created_at DESC",
        (seller_id,),
    ).fetchall()
    profile = connection.execute("SELECT profile_json FROM raw_sellers WHERE seller_id = ?", (seller_id,)).fetchone()

    profile_json = pretty_json(profile["profile_json"] if profile else None)
    prices = [row["price"] for row in ads if row["price"] is not None]
    active_ads = sum(1 for row in ads if row["removed_at"] is None)
    rating = ""
    if seller["reviews_count"]:
        rating = f'<div>{stars(seller["rating_average"])} · отзывов: {seller["reviews_count"]}</div>'
    details = [
        ("Тип", seller["account_type"] or "частное лицо"),
        ("Компания", seller["company_name"]),
        ("Агент / собственник", f"{seller['seller_kind']} — {seller['seller_kind_reason']} (оценка по признакам)"),
        ("Регистрация", seller["posting_since"] or seller["joined"]),
        ("Проверен", "да" if seller["verified"] else "нет"),
        ("Объявлений на сайте", seller["ads_count"]),
        ("В нашей БД", f"{len(ads)} (на сайте сейчас {active_ads})"),
        ("Медианная цена в БД", format_price(round(median(prices))) if prices else None),
        ("Сайт", seller["website"]),
        ("Адрес", seller["address"]),
        ("Часы работы", seller["working_hours"]),
        ("О себе", seller["about"]),
    ]
    details_html = "".join(
        f"<div>{esc(label)}</div><div>{esc(value)}</div>" for label, value in details if value not in (None, "")
    )

    body = f"""
<div class="ad-layout">
  <div>
    <h1>{esc(seller["name"])}</h1>
    <div class="box"><h3>Отзывы ({len(reviews)})</h3>{_reviews(reviews)}</div>
  </div>
  <div class="ad-side">
    <div class="box">{phone_links(seller["phone"])}{rating}</div>
    <div class="box"><div class="kv">{details_html}</div>
      <div style="margin-top:8px"><a href="/?seller={seller_id}">объявления автора списком</a> ·
      <a href="/stats?seller={seller_id}">аналитика</a></div></div>
  </div>
</div>
<div class="box"><h3>Объявления автора в БД: {len(ads)}</h3>{ad_cards_grid(connection, ads)}</div>
<div class="box"><h3>Технические данные</h3>
  <details><summary>Все поля таблицы sellers</summary>{fields_table(seller, set())}</details>
  <details><summary>Сырой профиль (profile_json)</summary>{profile_json}</details>
</div>"""
    return layout(seller["name"] or f"Автор {seller_id}", body)
