"""История (/history): ваши недавние поиски и просмотренные объявления. Хранится в data/web_history.db."""

import sqlite3
from urllib.parse import parse_qsl

from somontj import config
from somontj.web import history, list_filters
from somontj.web.common import ad_cards_grid, esc, format_local, layout, select_ads_sql
from somontj.web.list_page import PARAM_LABELS

HISTORY_LIMIT = int(config.WEB["history_limit"])  # сколько последних записей показывать (settings.json)


def _search_title(query: str) -> str:
    """Параметры поиска понятным текстом: «комнат от: 2 · свежие, дней: 7»."""
    parts = []
    for key, value in parse_qsl(query):
        label = PARAM_LABELS.get(key, key.removeprefix(list_filters.ATTR_PARAM_PREFIX))
        if key == "sort":
            label, value = "сортировка", list_filters.SORTS.get(value, (value, ""))[0]
        parts.append(label if value == "1" else f"{label}: {value}")
    return " · ".join(parts) or "без фильтров"


def history_page(connection: sqlite3.Connection, params: dict[str, str]) -> str:
    cleared = ""
    if params.get("clear"):
        history.clear()
        cleared = '<div class="box"><span class="badge ok">История очищена</span></div>'

    searches = history.recent_searches(HISTORY_LIMIT)
    search_rows = "".join(
        f'<tr><td><a href="{esc(row["page"])}?{esc(row["query"])}">{esc(_search_title(row["query"]))}</a></td>'
        f"<td>{'аналитика' if row['page'] == '/stats' else 'список'}</td>"
        f"<td class='num'>{row['times']}</td><td>{esc(format_local(row['last_at']))}</td></tr>"
        for row in searches
    )
    searches_block = '<span class="muted">Поисков пока нет</span>'
    if searches:
        searches_block = (
            "<table><tr><th>Поиск</th><th>Где</th><th class='num'>Раз</th><th>Последний раз</th></tr>"
            f"{search_rows}</table>"
        )

    viewed = history.recent_ads(HISTORY_LIMIT)
    viewed_block = '<span class="muted">Просмотренных объявлений пока нет</span>'
    if viewed:
        ad_ids = [row["ad_id"] for row in viewed]
        placeholders = ", ".join("?" for _ in ad_ids)
        ads = connection.execute(select_ads_sql(f"a.ad_id IN ({placeholders})", "a.ad_id"), ad_ids).fetchall()
        ads_by_id = {row["ad_id"]: row for row in ads}
        ordered = [ads_by_id[ad_id] for ad_id in ad_ids if ad_id in ads_by_id]  # как открывали: последние первыми
        viewed_block = ad_cards_grid(connection, ordered)

    body = f"""
<div class="toolbar"><h1>История</h1>
  <a class="btn light" href="/history?clear=1" onclick="return confirm('Очистить историю поисков и просмотров?')">
  Очистить историю</a></div>
{cleared}
<p class="muted">Хранится в {esc(config.WEB_HISTORY_DB.relative_to(config.PROJECT_DIR).as_posix())}
 — переживает перезапуск сайта. Время — {esc(config.WEB["timezone_name"])}.</p>
<div class="box"><h2>Недавние поиски</h2>{searches_block}</div>
<div class="box"><h2>Недавно просмотренные объявления</h2>{viewed_block}</div>"""
    return layout("История", body, active="/history")
