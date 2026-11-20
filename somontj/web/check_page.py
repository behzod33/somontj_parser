"""Проверка данных (/check): проблемы со ссылками на объявления, обходы, коды, заполненность полей."""

import sqlite3

from somontj.web import list_filters
from somontj.web.common import esc, layout

TABLES = [
    "raw_ads", "raw_ad_changes", "ads", "ad_attributes", "sellers", "seller_reviews", "raw_phones", "photos",
    "dict_rubrics", "dict_locations", "dict_attr_codes",
]


def _problems(connection: sqlite3.Connection) -> str:
    """Сколько объявлений с каждой проблемой; число — ссылка на эти объявления в списке."""
    total = connection.execute("SELECT COUNT(*) FROM ads").fetchone()[0]
    lines = []
    for key, (title, condition) in list_filters.PROBLEMS.items():
        count = connection.execute(f"SELECT COUNT(*) FROM ads a WHERE {condition}").fetchone()[0]
        share = count / total * 100 if total else 0
        badge = "ok" if count == 0 else ("bad" if share > 50 else "warn")
        lines.append(
            f'<tr><td>{esc(title)}</td><td class="num"><a href="/?problem={key}&view=table">{count}</a></td>'
            f'<td class="num"><span class="badge {badge}">{share:.0f}%</span></td></tr>',
        )
    return (
        f"<p class='muted'>Всего объявлений в БД: {total}. Число — ссылка на эти объявления.</p>"
        f"<table><tr><th>Проблема</th><th class='num'>Объявлений</th><th class='num'>Доля</th></tr>"
        f"{''.join(lines)}</table>"
    )


def _fill_table(connection: sqlite3.Connection, table: str) -> str:
    """Заполненность каждой колонки таблицы: сколько строк не пустые."""
    total = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    columns = [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]
    lines = []
    for column in columns:
        filled = connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT NULL AND {column} != ''",
        ).fetchone()[0]
        share = filled / total * 100 if total else 0
        lines.append(
            f"<tr><td>{esc(column)}</td><td class='num'>{filled} из {total}</td><td class='num'>{share:.0f}%</td>"
            f"<td style='width:40%'><div class='bar' style='width:{share:.0f}%'></div></td></tr>",
        )
    return f"<div class='table-wrap'><table>{''.join(lines)}</table></div>"


def _district_sources(connection: sqlite3.Connection) -> str:
    """Откуда взят район города — по городам из справочника районов."""
    rows = connection.execute(
        f"""
        SELECT city_name, COALESCE(district_admin_source, 'не определён') AS source, COUNT(*) AS ads
        FROM ads WHERE city_id IN ({list_filters.DISTRICT_CITY_IDS})
        GROUP BY city_name, source ORDER BY city_name, ads DESC
        """,
    ).fetchall()
    lines = "".join(
        f"<tr><td>{esc(row['city_name'])}</td><td>{esc(row['source'])}</td><td class='num'>{row['ads']}</td></tr>"
        for row in rows
    )
    note = (
        "<p class='muted'>district_field — название района в поле «Район»; description — «р-н …» в описании; "
        "landmark_manual / landmark_auto — ориентир из settings/districts.json; ambiguous — несколько районов. "
        "Ориентиры по данным: python -m scripts.district_landmarks.</p>"
    )
    return f"{note}<table><tr><th>Город</th><th>Откуда район</th><th class='num'>Объявлений</th></tr>{lines}</table>"


def _changes_and_duplicates(connection: sqlite3.Connection) -> str:
    """Сводка: изменения между обходами, устаревшие карточки, одна квартира в разных объявлениях, типы авторов."""
    changes_by_field = connection.execute(
        "SELECT field, COUNT(*) AS n, COUNT(DISTINCT ad_id) AS ads FROM raw_ad_changes GROUP BY field ORDER BY n DESC",
    ).fetchall()
    outdated = connection.execute("SELECT COUNT(*) FROM raw_ads WHERE card_outdated_at IS NOT NULL").fetchone()[0]
    groups = connection.execute(
        "SELECT COUNT(DISTINCT duplicate_group), COUNT(duplicate_group), "
        "COUNT(DISTINCT CASE WHEN duplicate_sellers > 1 THEN duplicate_group END) FROM ads",
    ).fetchone()
    kinds = connection.execute("SELECT seller_kind, COUNT(*) FROM sellers GROUP BY seller_kind").fetchall()
    change_lines = "".join(
        f"<tr><td>{esc(row['field'])}</td><td class='num'>{row['n']}</td><td class='num'>{row['ads']}</td></tr>"
        for row in changes_by_field
    ) or "<tr><td colspan=3 class='muted'>изменений пока нет — появятся при следующих обходах</td></tr>"
    kind_text = ", ".join(f"{esc(row[0])}: {row[1]}" for row in kinds)
    return (
        "<table><tr><th>Изменилось поле</th><th class='num'>Раз</th><th class='num'>Объявлений</th></tr>"
        f"{change_lines}</table>"
        f"<p>Карточек к перезагрузке (объявление изменилось): <b>{outdated}</b> — их обновит crawl_details.</p>"
        f"<p>Одна квартира в разных объявлениях: групп <b>{groups[0]}</b>, объявлений {groups[1]}, "
        f'групп с разными авторами {groups[2]} — <a href="/apartments">сравнить</a>, '
        f'<a href="/?hide_duplicates=1">список без повторов</a>.</p>'
        f"<p>Авторы (оценка по признакам): {kind_text}.</p>"
    )


def check_page(connection: sqlite3.Connection) -> str:
    table_counts = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES}
    count_rows = "".join(
        f"<tr><td>{table}</td><td class='num'>{count}</td></tr>" for table, count in table_counts.items()
    )

    runs = connection.execute("SELECT * FROM crawl_runs ORDER BY run_id DESC LIMIT 20").fetchall()
    run_rows = "".join(
        f"<tr><td>{run['run_id']}</td><td>{run['rubric_id']}</td>"
        f"<td style='max-width:360px'>{esc(run['filters'] or '{}')}</td>"
        f"<td>{esc(run['started_at'])}</td><td>{esc(run['status'])}</td><td class='num'>{esc(run['ads_seen'])}</td>"
        f"<td class='num'>{esc(run['ads_new'])}</td><td class='num'>{esc(run['ads_removed'])}</td></tr>"
        for run in runs
    )
    runs_header = "".join(
        f"<th>{title}</th>" for title in ["№", "Рубрика", "Фильтры", "Начало", "Статус", "Найдено", "Новых", "Снято"]
    )

    undecoded = connection.execute(
        """
        SELECT attr_key, value_raw, COUNT(*) AS ads FROM ad_attributes
        WHERE value_text IS NULL GROUP BY attr_key, value_raw ORDER BY ads DESC
        """,
    ).fetchall()
    if undecoded:
        undecoded_rows = "".join(
            f"<tr><td>{esc(row['attr_key'])}</td><td>{esc(row['value_raw'])}</td><td class='num'>{row['ads']}</td></tr>"
            for row in undecoded
        )
        undecoded_header = "<tr><th>Поле</th><th>Код</th><th class='num'>Объявлений</th></tr>"
        undecoded_block = f"<table>{undecoded_header}{undecoded_rows}</table>"
    else:
        undecoded_block = '<span class="badge ok">✓ все коды расшифрованы</span>'

    body = f"""
<h1>Проверка данных</h1>
<div class="box"><h2>Проблемы</h2>{_problems(connection)}</div>
<div class="box"><h2>Изменения, одна квартира в разных объявлениях, авторы</h2>
{_changes_and_duplicates(connection)}</div>
<div class="box"><h2>Район города</h2>{_district_sources(connection)}</div>
<div class="box"><h2>Коды характеристик без расшифровки</h2>{undecoded_block}</div>
<div class="box"><h2>Обходы (последние 20)</h2>
  <div class="table-wrap"><table><tr>{runs_header}</tr>{run_rows}</table></div></div>
<div class="box"><h2>Строк в таблицах</h2><table>{count_rows}</table></div>
<div class="box"><h2>Заполненность полей: объявления (ads)</h2>{_fill_table(connection, "ads")}</div>
<div class="box"><h2>Заполненность полей: авторы (sellers)</h2>{_fill_table(connection, "sellers")}</div>"""
    return layout("Проверка данных", body, active="/check")
