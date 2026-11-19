"""История мини-сайта: что вы искали и какие объявления открывали.

Хранится в отдельном файле data/web_history.db (путь — settings.json, paths.web_history_db), чтобы основная БД
по-прежнему открывалась только на чтение. Файл переживает перезапуск сайта и очистку браузера.
"""

import sqlite3
from contextlib import closing
from typing import Any
from urllib.parse import urlencode

from somontj import config, db

SCHEMA = """
CREATE TABLE IF NOT EXISTS searches (
    page        TEXT NOT NULL,              -- / или /stats
    query       TEXT NOT NULL,              -- параметры поиска (без номера страницы и вида)
    times       INTEGER NOT NULL DEFAULT 1, -- сколько раз открывали
    first_at    TEXT NOT NULL,              -- UTC
    last_at     TEXT NOT NULL,              -- UTC
    PRIMARY KEY (page, query)
);
CREATE TABLE IF NOT EXISTS viewed_ads (
    ad_id       INTEGER PRIMARY KEY,
    times       INTEGER NOT NULL DEFAULT 1,
    first_at    TEXT NOT NULL,
    last_at     TEXT NOT NULL
);
"""

# Параметры, которые не меняют выборку: их в историю поисков не пишем
NOT_SEARCH_PARAMS = {"page", "view"}


def _run(sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    """Выполняет запрос к файлу истории: открыть, выполнить, сохранить, закрыть."""
    config.WEB_HISTORY_DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(config.WEB_HISTORY_DB)) as connection:
        connection.row_factory = sqlite3.Row
        connection.executescript(SCHEMA)
        rows = connection.execute(sql, params).fetchall()
        connection.commit()
        return rows


def search_query(params: dict[str, str]) -> str:
    """Параметры поиска одной строкой (в постоянном порядке), без страницы и вида."""
    search_params = {key: value for key, value in sorted(params.items()) if key not in NOT_SEARCH_PARAMS and value}
    return urlencode(search_params)


def remember_search(page: str, params: dict[str, str]) -> None:
    query = search_query(params)
    if not query:
        return  # открыли без фильтров — это не поиск
    now = db.now_utc()
    _run(
        """
        INSERT INTO searches (page, query, first_at, last_at) VALUES (?, ?, ?, ?)
        ON CONFLICT (page, query) DO UPDATE SET times = times + 1, last_at = excluded.last_at
        """,
        (page, query, now, now),
    )


def remember_ad(ad_id: int) -> None:
    now = db.now_utc()
    _run(
        """
        INSERT INTO viewed_ads (ad_id, first_at, last_at) VALUES (?, ?, ?)
        ON CONFLICT (ad_id) DO UPDATE SET times = times + 1, last_at = excluded.last_at
        """,
        (ad_id, now, now),
    )


def recent_searches(limit: int) -> list[sqlite3.Row]:
    return _run("SELECT * FROM searches ORDER BY last_at DESC LIMIT ?", (limit,))


def last_search(page: str) -> sqlite3.Row | None:
    rows = _run("SELECT * FROM searches WHERE page = ? ORDER BY last_at DESC LIMIT 1", (page,))
    return rows[0] if rows else None


def recent_ads(limit: int) -> list[sqlite3.Row]:
    return _run("SELECT * FROM viewed_ads ORDER BY last_at DESC LIMIT ?", (limit,))


def viewed_ad_ids() -> set[int]:
    return {row["ad_id"] for row in _run("SELECT ad_id FROM viewed_ads")}


def clear() -> None:
    _run("DELETE FROM searches")
    _run("DELETE FROM viewed_ads")
