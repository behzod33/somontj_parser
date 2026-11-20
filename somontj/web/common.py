"""Общее для страниц мини-сайта: каркас, стили, форматирование, карточка объявления."""

import html
import json
import re
import sqlite3
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from somontj import config
from somontj.web import history

# Телефон объявления, а если его нет — телефон автора (по умолчанию телефон запрашивается один на автора)
PHONE_SQL = "COALESCE(a.phone, (SELECT s.phone FROM sellers s WHERE s.seller_id = a.seller_id))"
MAIN_PHOTO_SQL = "(SELECT p.file_path FROM photos p WHERE p.ad_id = a.ad_id ORDER BY p.position LIMIT 1)"
SELLER_NAME_SQL = "(SELECT s.name FROM sellers s WHERE s.seller_id = a.seller_id)"
SELLER_KIND_SQL = "(SELECT s.seller_kind FROM sellers s WHERE s.seller_id = a.seller_id)"

# Главные характеристики для карточки (ключ → как показать) и единицы — в settings/settings.json, раздел web
KEY_FACTS: dict[str, str] = config.WEB["key_facts"]
UNITS: dict[str, str] = config.WEB["units"]

CSS = """
:root { color-scheme: light; --green: #1f6f43; --green-light: #e7f3ec; --bg: #f3f4f6; --card: #fff;
        --text: #1d1d1f; --muted: #6b7280; --line: #e5e7eb; --warn: #fff1dc; --bad: #fde2e2; --ok: #dcf5e4;
        --input: #fff; --badge: #eef0f3; --photo: #e5e7eb; --pre: #f7f7f8; --shadow: rgba(0,0,0,.12);
        --green-bg: #1f6f43; }
:root[data-theme="dark"] { color-scheme: dark; --green: #4dbb7a; --green-light: #173c2a; --bg: #111513;
        --card: #1b211e; --text: #ecf2ee; --muted: #a6b0aa; --line: #334039; --warn: #4b3a1d;
        --bad: #512929; --ok: #1d4930; --input: #242c27; --badge: #303a34; --photo: #242b27;
        --pre: #151a17; --shadow: rgba(0,0,0,.4);
        --green-bg: #24683f; }
* { box-sizing: border-box; }
body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0; background: var(--bg);
       color: var(--text); font-size: 14px; }
a { color: var(--green); }
header { background: var(--green-bg); color: #fff; position: sticky; top: 0; z-index: 10; }
header .inner { max-width: 1240px; margin: 0 auto; padding: 8px 16px; display: flex; gap: 16px; align-items: center;
                flex-wrap: wrap; }
header a { color: #fff; text-decoration: none; font-weight: 600; padding: 4px 8px; border-radius: 6px; }
header a.active, header a:hover { background: rgba(255,255,255,.18); }
header .search-and-theme { margin-left: auto; display: flex; gap: 8px; align-items: center; }
header input { padding: 6px 10px; border-radius: 6px; border: 0; width: 220px; max-width: 50vw;
               background: var(--input); color: var(--text); }
.theme-toggle { border: 0; border-radius: 6px; background: rgba(255,255,255,.18); color: #fff;
                width: 32px; height: 32px; cursor: pointer; font-size: 17px; }
main { max-width: 1240px; margin: 0 auto; padding: 16px; }
h1 { font-size: 22px; margin: 0 0 8px; }
h2 { font-size: 18px; margin: 0 0 10px; }
h3 { font-size: 16px; margin: 0 0 8px; }
.box { background: var(--card); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px;
       box-shadow: 0 1px 2px rgba(0,0,0,.05); }
.muted { color: var(--muted); font-size: 12px; }
.price { font-weight: 700; font-size: 18px; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; background: var(--badge);
         margin: 2px 2px 0 0; white-space: nowrap; }
.badge.warn { background: var(--warn); } .badge.bad { background: var(--bad); } .badge.ok { background: var(--ok); }
.btn { display: inline-block; padding: 7px 12px; border-radius: 8px; background: var(--green-bg); color: #fff;
       text-decoration: none; border: 0; cursor: pointer; font-size: 14px; }
.btn.light { background: var(--green-light); color: var(--green); }
table { border-collapse: collapse; width: 100%; }
td, th { border-bottom: 1px solid var(--line); padding: 6px 8px; text-align: left; vertical-align: top; }
th { color: var(--muted); font-weight: 600; font-size: 12px; }
td.num, th.num { text-align: right; white-space: nowrap; }
.table-wrap { overflow-x: auto; }
pre { background: var(--pre); padding: 10px; overflow: auto; max-height: 420px; font-size: 12px; border-radius: 6px; }
details summary { cursor: pointer; color: var(--green); margin: 6px 0; }

/* Фильтры */
details.filters-wrap > summary { list-style: none; display: inline-block; margin: 0 0 10px; }
details.filters-wrap > summary::-webkit-details-marker { display: none; }
form.filters { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }
form.filters label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--muted); }
form.filters input, form.filters select { padding: 6px; font-size: 14px; border: 1px solid var(--line);
                                          border-radius: 6px; background: var(--input); color: var(--text);
                                          width: 100%; }
form.filters .checks { display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: center; grid-column: 1 / -1; }
form.filters .checks label { flex-direction: row; align-items: center; gap: 5px; color: var(--text); font-size: 13px; }
form.filters .checks input { width: auto; }
form.filters .actions { display: flex; gap: 8px; align-items: end; }
.toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
           margin-bottom: 10px; }
.chips a { margin-right: 6px; }

/* Карточки */
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 14px; }
.card { background: var(--card); border-radius: 10px; overflow: hidden; text-decoration: none; color: inherit;
        box-shadow: 0 1px 2px var(--shadow); transition: box-shadow .15s; display: flex; flex-direction: column; }
.card:hover { box-shadow: 0 4px 14px var(--shadow); }
.card .photo { position: relative; aspect-ratio: 4 / 3; background: var(--photo); overflow: hidden; flex: none; }
.card .photo img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
.card .photo .count { position: absolute; right: 8px; bottom: 8px; background: rgba(0,0,0,.6); color: #fff;
                      font-size: 11px; padding: 2px 7px; border-radius: 999px; }
.nophoto { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center;
           color: var(--muted); }
.card .body { padding: 10px 12px; display: flex; flex-direction: column; gap: 3px; }
.card .title { font-weight: 500; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2;
               -webkit-box-orient: vertical; }
.facts { color: var(--text); font-size: 13px; }

/* Пагинация */
.pager { display: flex; flex-wrap: wrap; gap: 4px; margin: 14px 0; }
.pager a, .pager span { padding: 5px 10px; border-radius: 6px; background: var(--card); text-decoration: none; }
.pager span.current { background: var(--green-bg); color: #fff; }

/* Объявление */
.ad-layout { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 16px; align-items: start; }
.ad-side { position: sticky; top: 64px; }
.gallery-main { position: relative; background: #111; border-radius: 10px; overflow: hidden; aspect-ratio: 4 / 3; }
.gallery-main img { width: 100%; height: 100%; object-fit: contain; display: block; }
.gallery-main button { position: absolute; top: 50%; transform: translateY(-50%); background: rgba(0,0,0,.5);
                       color: #fff; border: 0; font-size: 26px; width: 42px; height: 42px; border-radius: 50%;
                       cursor: pointer; }
.gallery-main .prev { left: 10px; } .gallery-main .next { right: 10px; }
.gallery-main .counter { position: absolute; left: 10px; bottom: 10px; color: #fff; background: rgba(0,0,0,.55);
                         padding: 2px 8px; border-radius: 999px; font-size: 12px; }
.thumbs { display: flex; gap: 6px; overflow-x: auto; margin-top: 8px; }
.thumbs img { height: 64px; border-radius: 6px; cursor: pointer; opacity: .6; border: 2px solid transparent; }
.thumbs img.active { opacity: 1; border-color: var(--green); }
.description { white-space: pre-wrap; line-height: 1.5; }
.kv { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; }
.kv div:nth-child(odd) { color: var(--muted); }
.phone { font-size: 18px; font-weight: 700; letter-spacing: .5px; }
.stars { color: #f5a623; letter-spacing: 1px; }
.nav-links { display: flex; justify-content: space-between; margin-bottom: 10px; }

/* Аналитика */
.bar-row { display: grid; grid-template-columns: 140px 1fr 50px; gap: 8px; align-items: center; margin: 3px 0; }
.bar { background: var(--green); height: 14px; border-radius: 3px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; }
.kpi { background: var(--card); border-radius: 10px; padding: 12px; box-shadow: 0 1px 2px rgba(0,0,0,.05); }
.kpi .value { font-size: 20px; font-weight: 700; }

@media (max-width: 860px) {
  .ad-layout { grid-template-columns: 1fr; }
  .ad-side { position: static; }
  header input { width: 140px; }
}
"""

NAV = [
    ("/", "Объявления"),
    ("/apartments", "Одна квартира"),
    ("/stats", "Аналитика"),
    ("/history", "История"),
    ("/check", "Проверка данных"),
]

# Время в БД — UTC; показываем по местному времени (settings.json: web.timezone_offset_hours, Душанбе UTC+5)
LOCAL_OFFSET = timedelta(hours=float(config.WEB["timezone_offset_hours"]))
DB_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def to_local(utc_text: str | None) -> datetime | None:
    """«2026-11-19 09:05:00» (UTC) → время Душанбе."""
    if not utc_text:
        return None
    return datetime.strptime(utc_text, DB_TIME_FORMAT) + LOCAL_OFFSET


def local_to_utc_text(local_value: datetime) -> str:
    """Местное время → строка UTC для сравнения с полями БД."""
    return (local_value - LOCAL_OFFSET).strftime(DB_TIME_FORMAT)


def format_local(utc_text: str | None) -> str:
    """«19.11.2026 14:05» по местному времени; нет даты — «—»."""
    local_value = to_local(utc_text)
    return local_value.strftime("%d.%m.%Y %H:%M") if local_value else "—"


def time_ago(utc_text: str | None) -> str:
    """Сколько прошло: «5 мин назад», «3 ч назад», «12 дн назад»."""
    if not utc_text:
        return ""
    passed = datetime.now(timezone.utc).replace(tzinfo=None) - datetime.strptime(utc_text, DB_TIME_FORMAT)
    minutes = int(passed.total_seconds() // 60)
    if minutes < 60:
        return f"{max(minutes, 0)} мин назад"
    if minutes < 24 * 60:
        return f"{minutes // 60} ч назад"
    return f"{minutes // (24 * 60)} дн назад"


def activity_text(row: sqlite3.Row) -> str:
    """Когда объявление было активным: поднято или опубликовано, время Душанбе и сколько прошло."""
    raised_later = bool(row["raised_at"]) and (row["raised_at"] or "") > (row["created_at"] or "")
    action = "поднято" if raised_later else "опубликовано"
    moment = row["last_activity_at"]
    return f"{action} {format_local(moment)} · {time_ago(moment)}"


def esc(value: Any) -> str:
    """Текст для HTML (защита от тегов в данных)."""
    return html.escape("" if value is None else str(value))


def photo_url(file_path: str | None) -> str | None:
    """Путь фото из БД (data/photos/…) → адрес на мини-сайте."""
    return "/" + file_path if file_path else None


def format_number(value: float | int | None) -> str:
    """12345 → «12 345»; None → «—»."""
    if value is None:
        return "—"
    return f"{round(value):,}".replace(",", " ")


def format_price(price: int | None, currency: str | None = "c.") -> str:
    if price is None:
        return "цена не указана"
    return f"{format_number(price)} {esc(currency or '')}"


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def query_string(params: dict[str, str], **changes: Any) -> str:
    """Текущие параметры адреса с изменениями; пустые значения убираются. Возвращает «?…» или «»."""
    merged: dict[str, Any] = {**params, **changes}
    cleaned = {key: value for key, value in merged.items() if value not in (None, "")}
    return "?" + urlencode(cleaned) if cleaned else ""


def layout(title: str, body: str, active: str = "", search: str = "") -> str:
    """Общий каркас страницы: шапка с меню и быстрым поиском."""
    nav = "".join(
        f'<a href="{path}" class="{"active" if path == active else ""}">{text}</a>' for path, text in NAV
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<script>
(() => {{
  const saved = localStorage.getItem("somontj-theme");
  const theme = saved || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.dataset.theme = theme;
}})();
</script>
<title>{esc(title)}</title><style>{CSS}</style></head>
<body><header><div class="inner">{nav}
<div class="search-and-theme">
<form action="/" method="get"><input name="q" placeholder="Поиск по тексту…" value="{esc(search)}"></form>
<button class="theme-toggle" type="button" aria-label="Переключить тему" title="Переключить тему">☀</button>
</div>
</div></header>
<main>{body}</main>
<script>
(() => {{
  const button = document.querySelector(".theme-toggle");
  const refresh = () => {{
    const dark = document.documentElement.dataset.theme === "dark";
    button.textContent = dark ? "☀" : "☾";
    button.setAttribute("aria-label", dark ? "Включить светлую тему" : "Включить тёмную тему");
  }};
  button.addEventListener("click", () => {{
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("somontj-theme", next);
    refresh();
  }});
  refresh();
}})();
</script></body></html>"""


def pretty_json(text: str | None) -> str:
    if not text:
        return '<span class="muted">нет</span>'
    return f"<pre>{esc(json.dumps(json.loads(text), ensure_ascii=False, indent=2))}</pre>"


def fields_table(row: sqlite3.Row, skip: set[str]) -> str:
    """Все поля строки таблицей: имя поля — значение."""
    lines = []
    for key in row.keys():
        if key in skip:
            continue
        value = row[key]
        shown = '<span class="muted">—</span>' if value in (None, "") else esc(value)
        lines.append(f"<tr><th>{esc(key)}</th><td>{shown}</td></tr>")
    return f"<div class='table-wrap'><table>{''.join(lines)}</table></div>"


def stars(rating: float | None) -> str:
    if not rating:
        return ""
    full = round(rating)
    return f'<span class="stars">{"★" * full}{"☆" * (5 - full)}</span> {rating:.1f}'


def phone_links(phone: str | None) -> str:
    """Телефон с кнопками «позвонить» и WhatsApp."""
    if not phone:
        return '<span class="muted">телефон не загружен (scripts.crawl_contacts)</span>'
    digits = re.sub(r"\D", "", phone)
    return (
        f'<div class="phone">{esc(phone)}</div>'
        f'<a class="btn" href="tel:{esc(phone)}">Позвонить</a> '
        f'<a class="btn light" href="https://wa.me/{digits}" target="_blank">WhatsApp</a>'
    )


# ---------- Характеристики и карточка объявления ----------


def load_attributes(connection: sqlite3.Connection, ad_ids: list[int]) -> dict[int, dict[str, sqlite3.Row]]:
    """Характеристики объявлений одним запросом: ad_id → attr_key → строка ad_attributes."""
    result: dict[int, dict[str, sqlite3.Row]] = {ad_id: {} for ad_id in ad_ids}
    if not ad_ids:
        return result
    placeholders = ", ".join("?" for _ in ad_ids)
    rows = connection.execute(f"SELECT * FROM ad_attributes WHERE ad_id IN ({placeholders})", ad_ids)
    for row in rows:
        result[row["ad_id"]][row["attr_key"]] = row
    return result


def facts_line(attributes: dict[str, sqlite3.Row]) -> str:
    """Главные характеристики одной строкой: «60 м² · 5 этаж · Новый ремонт».

    Для рубрик без площади/этажа/ремонта — первые три характеристики объявления.
    """
    parts = []
    for key, template in KEY_FACTS.items():
        attribute = attributes.get(key)
        if attribute is not None and attribute["value_text"]:
            parts.append(template.format(attribute["value_text"]))
    if not parts:
        for attribute in list(attributes.values())[:3]:
            parts.append(f"{attribute['attr_label'] or attribute['attr_key']}: {attribute['value_text']}")
    return " · ".join(esc(part) for part in parts)


def ad_card(row: sqlite3.Row, attributes: dict[str, sqlite3.Row], viewed: bool = False) -> str:
    """Карточка объявления для сетки. В row нужны поля ads и main_photo, phone_any."""
    image_url = photo_url(row["main_photo"])
    if image_url:
        image = f'<img src="{esc(image_url)}" loading="lazy" alt="">'
    else:
        image = '<div class="nophoto">фото не скачано</div>'
    count = f'<span class="count">📷 {row["photos_downloaded"]}/{row["photos_count"]}</span>'

    badges = []
    if row["removed_at"]:
        badges.append('<span class="badge bad">снято с сайта</span>')
    if row["phone_any"]:
        badges.append('<span class="badge ok">телефон</span>')
    if not row["has_card"]:
        badges.append('<span class="badge warn">нет карточки</span>')
    if (row["price_change_pct"] or 0) < 0:
        badges.append(f'<span class="badge ok">цена ↓ {abs(row["price_change_pct"]):.0f}%</span>')
    if (row["price_change_pct"] or 0) > 0:
        badges.append(f'<span class="badge warn">цена ↑ {row["price_change_pct"]:.0f}%</span>')
    if row["quality_issues"]:
        badges.append(f'<span class="badge bad" title="{esc(row["quality_issues"])}">данные под вопросом</span>')
    if row["duplicate_count"]:
        title = esc(row["duplicate_reason"] or "")
        badges.append(
            f'<span class="badge warn" title="{title}">квартира в {row["duplicate_count"]} объявл.</span>',
        )
    if row["seller_kind"]:
        badges.append(f'<span class="badge">{esc(row["seller_kind"])}</span>')
    if viewed:
        badges.append('<span class="badge">👁 просмотрено</span>')

    place = " · ".join(esc(part) for part in [row["subrubric_name"], row["district_admin"], row["district"]] if part)
    return f"""
<a class="card" href="/ad?id={row["ad_id"]}">
  <div class="photo">{image}{count}</div>
  <div class="body">
    <div class="price">{format_price(row["price"], row["currency"])}</div>
    <div class="facts">{facts_line(attributes)}</div>
    <div class="title">{esc(row["title"])}</div>
    <div class="muted">{place}</div>
    <div class="muted">{esc(activity_text(row))} · id {row["ad_id"]}</div>
    <div>{"".join(badges)}</div>
  </div>
</a>"""


def ad_cards_grid(connection: sqlite3.Connection, rows: list[sqlite3.Row]) -> str:
    """Сетка карточек для списка строк ads (с main_photo и phone_any)."""
    attributes = load_attributes(connection, [row["ad_id"] for row in rows])
    viewed = history.viewed_ad_ids()
    cards = "".join(ad_card(row, attributes[row["ad_id"]], row["ad_id"] in viewed) for row in rows)
    return f'<div class="grid">{cards}</div>' if cards else '<p class="muted">Ничего не найдено</p>'


def select_ads_sql(where: str, order_by: str) -> str:
    """SELECT объявлений с главным фото, телефоном (объявления или автора) и именем автора."""
    return f"""
        SELECT a.*, {MAIN_PHOTO_SQL} AS main_photo, {PHONE_SQL} AS phone_any, {SELLER_NAME_SQL} AS seller_name,
               {SELLER_KIND_SQL} AS seller_kind
        FROM ads a WHERE {where} ORDER BY {order_by}
    """
