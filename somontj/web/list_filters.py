"""Фильтры и сортировки списка объявлений. Общие для списка, аналитики и выгрузки CSV.

Значения из адреса передаются в SQL только параметрами (?). Имена колонок и выражения сортировки берутся
только из словарей этого модуля, не из адреса.
"""

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from somontj import config, db, districts
from somontj.web.common import PHONE_SQL, esc, local_to_utc_text, query_string

# Города, для которых есть справочник районов (числа из файла, не из адреса)
DISTRICT_CITY_IDS = ", ".join(str(int(city_id)) for city_id in districts.load_file()["cities"]) or "NULL"

SORTS = {
    "fresh": ("сначала свежие", "a.last_activity_at DESC"),  # позднее из публикации и поднятия
    "new": ("по дате публикации", "a.created_at DESC"),
    "old": ("сначала старые", "a.created_at ASC"),
    "price_asc": ("сначала дешёвые", "a.price IS NULL, a.price ASC"),
    "price_desc": ("сначала дорогие", "a.price DESC"),
    "photos": ("больше фото", "a.photos_downloaded DESC"),
}

# Проблемы данных: значение параметра problem → (подпись, условие SQL)
PROBLEMS = {
    "no_photos": ("фото скачаны не все", "a.photos_downloaded < a.photos_count"),
    "no_card": ("нет подробной карточки", "a.has_card = 0"),
    "no_phone": ("нет телефона", f"{PHONE_SQL} IS NULL"),
    "coords_placeholder": (
        "координаты пустые: заглушка (центр города или общая точка многих авторов)",
        "a.coords_is_exact = 0",
    ),
    "no_coords": ("сайт не дал координат", "a.coords_status IS NULL"),
    "no_price": ("нет цены", "a.price IS NULL"),
    "no_description": ("нет описания", "a.description IS NULL"),
    "undecoded": (
        "есть нерасшифрованные коды",
        "EXISTS (SELECT 1 FROM ad_attributes x WHERE x.ad_id = a.ad_id AND x.value_text IS NULL)",
    ),
    "removed": ("снято с сайта", "a.removed_at IS NOT NULL"),
    "suspicious": ("подозрительные значения (площадь, цена)", "a.quality_issues IS NOT NULL"),
    "no_district_admin": (
        "район города не определён (для городов из settings/districts.json)",
        f"a.district_admin IS NULL AND a.city_id IN ({DISTRICT_CITY_IDS})",
    ),
}

# Параметры характеристик с кодами: attr.<ключ>=<код>, например attr.attrs__remont=1
ATTR_PARAM_PREFIX = "attr."


def where(params: dict[str, str]) -> tuple[str, list[Any]]:
    """Условия WHERE по параметрам адреса. Возвращает (условие, значения)."""
    conditions = ["1 = 1"]
    values: list[Any] = []

    simple_filters = [
        ("subrubric", "a.subrubric_id = ?", int),
        ("city", "a.city_id = ?", int),
        ("district_admin", "a.district_admin = ?", str),
        ("seller_kind", "(SELECT s.seller_kind FROM sellers s WHERE s.seller_id = a.seller_id) = ?", str),
        ("duplicate_group", "a.duplicate_group = ?", int),
        ("price_min", "a.price >= ?", int),
        ("price_max", "a.price <= ?", int),
        ("rooms_min", "a.rooms >= ?", int),
        ("rooms_max", "a.rooms <= ?", int),
        ("seller", "a.seller_id = ?", int),
        ("district", "instr(py_lower(a.district), py_lower(?)) > 0", str),
        ("q", "instr(py_lower(a.title || ' ' || COALESCE(a.description, '')), py_lower(?)) > 0", str),
    ]
    for name, condition, convert in simple_filters:
        if params.get(name):
            conditions.append(condition)
            values.append(convert(params[name]))

    # Площадь и этаж — очищенные числа из ads (неправдоподобная площадь там NULL, цокольный этаж = 0)
    numeric_filters = [
        ("area_min", "a.area_m2 >= ?"),
        ("area_max", "a.area_m2 <= ?"),
        ("floor_min", "a.floor >= ?"),
        ("floor_max", "a.floor <= ?"),
    ]
    for name, condition in numeric_filters:
        if params.get(name):
            conditions.append(condition)
            values.append(float(params[name]))

    for name, value in params.items():
        if name.startswith(ATTR_PARAM_PREFIX) and value:
            conditions.append(
                "EXISTS (SELECT 1 FROM ad_attributes x WHERE x.ad_id = a.ad_id AND x.attr_key = ? AND x.value_raw = ?)",
            )
            values.extend([name[len(ATTR_PARAM_PREFIX):], value])

    # Свежесть: последняя активность (публикация или поднятие); даты в адресе — по местному времени
    if params.get("fresh_days"):
        conditions.append("a.last_activity_at >= ?")
        values.append(db.utc_days_ago(int(params["fresh_days"])))
    if params.get("date_from"):
        conditions.append("a.last_activity_at >= ?")
        values.append(local_to_utc_text(datetime.strptime(params["date_from"], "%Y-%m-%d")))
    if params.get("date_to"):
        conditions.append("a.last_activity_at < ?")
        day_after = datetime.strptime(params["date_to"], "%Y-%m-%d") + timedelta(days=1)
        values.append(local_to_utc_text(day_after))

    if params.get("with_photos"):
        conditions.append("a.photos_downloaded > 0")
    if params.get("with_phone"):
        conditions.append(f"{PHONE_SQL} IS NOT NULL")
    if params.get("exact_coords"):
        conditions.append("a.coords_is_exact = 1")
    if params.get("price_dropped"):
        conditions.append("a.price_change_pct < 0")
    if params.get("hide_duplicates"):
        # из группы «одна квартира» показываем одно объявление — с наименьшим id (он же номер группы)
        conditions.append("(a.duplicate_group IS NULL OR a.ad_id = a.duplicate_group)")
    if params.get("active"):
        conditions.append("a.removed_at IS NULL")
    problem = PROBLEMS.get(params.get("problem", ""))
    if problem is not None:
        conditions.append(problem[1])
    return " AND ".join(conditions), values


def order_by(params: dict[str, str]) -> str:
    return SORTS.get(params.get("sort", "fresh"), SORTS["fresh"])[1]


# ---------- Форма ----------


def _options(rows: list[tuple[Any, str, int]], selected: str, empty_text: str = "все") -> str:
    """<option> из (значение, текст, количество)."""
    options = [f'<option value="">{empty_text}</option>']
    for value, text, count in rows:
        is_selected = " selected" if str(value) == selected else ""
        options.append(f'<option value="{esc(value)}"{is_selected}>{esc(text)} ({count})</option>')
    return "".join(options)


def _coded_attributes(connection: sqlite3.Connection) -> dict[str, tuple[str, list[tuple[str, str, int]]]]:
    """Характеристики с кодами, которые есть в объявлениях: ключ → (подпись, [(код, текст, объявлений)])."""
    rows = connection.execute(
        """
        SELECT x.attr_key, MIN(x.attr_label) AS label, x.value_raw AS code, MIN(x.value_text) AS text,
               COUNT(*) AS ads
        FROM ad_attributes x
        WHERE x.attr_key IN (SELECT DISTINCT attr_key FROM dict_attr_codes)
        GROUP BY x.attr_key, x.value_raw
        ORDER BY x.attr_key, x.value_raw
        """,
    ).fetchall()
    result: dict[str, tuple[str, list[tuple[str, str, int]]]] = {}
    for row in rows:
        label, options = result.setdefault(row["attr_key"], (row["label"] or row["attr_key"], []))
        options.append((row["code"], row["text"] or f"код {row['code']}", row["ads"]))
    return result


def filters_form(connection: sqlite3.Connection, params: dict[str, str], action: str = "/") -> str:
    subrubrics = [
        (row[0], row[1] or "без подрубрики", row[2])
        for row in connection.execute(
            "SELECT subrubric_id, subrubric_name, COUNT(*) FROM ads GROUP BY subrubric_id ORDER BY subrubric_id",
        )
    ]
    city_rows = connection.execute(
        "SELECT city_id, city_name, COUNT(*) AS ads FROM ads GROUP BY city_id ORDER BY ads DESC",
    )
    cities = [(row[0], row[1] or "неизвестно", row[2]) for row in city_rows]
    admin_rows = connection.execute(
        "SELECT district_admin, COUNT(*) AS ads FROM ads WHERE district_admin IS NOT NULL "
        "GROUP BY district_admin ORDER BY district_admin",
    )
    admin_districts = [(row[0], row[0], row[1]) for row in admin_rows]
    admin_options = _options(admin_districts, params.get("district_admin", ""))
    kind_rows = connection.execute(
        "SELECT s.seller_kind, COUNT(*) FROM ads a JOIN sellers s ON s.seller_id = a.seller_id "
        "WHERE s.seller_kind IS NOT NULL GROUP BY s.seller_kind ORDER BY s.seller_kind",
    )
    kind_options = _options([(row[0], row[0], row[1]) for row in kind_rows], params.get("seller_kind", ""))

    def number_input(name: str, label: str) -> str:
        return f'<label>{label}<input name="{name}" type="number" value="{esc(params.get(name))}"></label>'

    def text_input(name: str, label: str) -> str:
        return f'<label>{label}<input name="{name}" value="{esc(params.get(name))}"></label>'

    def date_input(name: str, label: str) -> str:
        return f'<label>{label}<input name="{name}" type="date" value="{esc(params.get(name))}"></label>'

    fresh_options = '<option value="">за всё время</option>' + "".join(
        f'<option value="{days}"{" selected" if params.get("fresh_days") == str(days) else ""}>'
        f"за {days} дн.</option>"
        for days in config.WEB["fresh_days_options"]
    )

    def checkbox(name: str, text: str) -> str:
        checked = " checked" if params.get(name) else ""
        return f'<label><input type="checkbox" name="{name}" value="1"{checked}>{text}</label>'

    attribute_selects = "".join(
        f'<label>{esc(label)}<select name="{ATTR_PARAM_PREFIX}{esc(key)}">'
        f"{_options(options, params.get(ATTR_PARAM_PREFIX + key, ''))}</select></label>"
        for key, (label, options) in _coded_attributes(connection).items()
    )
    problem_options = _options(
        [(key, text, 0) for key, (text, _) in PROBLEMS.items()],
        params.get("problem", ""),
        "нет",
    ).replace(" (0)", "")
    sort_options = "".join(
        f'<option value="{key}"{" selected" if params.get("sort") == key else ""}>{text}</option>'
        for key, (text, _) in SORTS.items()
    )
    view_input = f'<input type="hidden" name="view" value="{esc(params.get("view"))}">' if params.get("view") else ""
    selected_count = sum(
        1 for name, value in params.items() if value and name not in ("page", "view", "sort")
    )
    summary_text = f"Фильтры · выбрано: {selected_count}" if selected_count else "Фильтры"

    # На узком экране форма свёрнута, чтобы объявления были видны сразу
    return f"""
<details class="filters-wrap" open>
<summary class="btn light">{summary_text}</summary>
<script>if (window.innerWidth < 860) document.currentScript.parentElement.removeAttribute('open');</script>
<form class="filters box" method="get" action="{action}">
  {number_input("rooms_min", "Комнат от")}
  {number_input("rooms_max", "Комнат до")}
  <label>Свежесть (опубл./поднято)<select name="fresh_days">{fresh_options}</select></label>
  {date_input("date_from", "Активность с")}
  {date_input("date_to", "Активность по")}
  <label>Подрубрика<select name="subrubric">{_options(subrubrics, params.get("subrubric", ""))}</select></label>
  <label>Город<select name="city">{_options(cities, params.get("city", ""))}</select></label>
  <label>Район города<select name="district_admin">{admin_options}</select></label>
  {number_input("price_min", "Цена от")}
  {number_input("price_max", "Цена до")}
  {number_input("area_min", "Площадь от, м²")}
  {number_input("area_max", "Площадь до, м²")}
  {number_input("floor_min", "Этаж от (0 — цокольный)")}
  {number_input("floor_max", "Этаж до")}
  {attribute_selects}
  {text_input("district", "Район/ориентир содержит")}
  {text_input("q", "Текст")}
  {number_input("seller", "Автор (id)")}
  <label>Агент / собственник<select name="seller_kind">{kind_options}</select></label>
  <label>Проблема данных<select name="problem">{problem_options}</select></label>
  <label>Сортировка<select name="sort">{sort_options}</select></label>
  <div class="checks">
    {checkbox("with_photos", "есть фото")}
    {checkbox("with_phone", "есть телефон")}
    {checkbox("exact_coords", "точные координаты")}
    {checkbox("price_dropped", "цена снижалась")}
    {checkbox("hide_duplicates", "одна квартира — одно объявление")}
    {checkbox("active", "только на сайте")}
    {view_input}
    <span class="actions"><button class="btn" type="submit">Показать</button>
    <a class="btn light" href="{action}">Сбросить</a></span>
  </div>
</form>
</details>"""


def reset_link(params: dict[str, str], name: str) -> str:
    """Ссылка «снять фильтр name» для строки выбранных фильтров."""
    return query_string(params, **{name: None, "page": None})
