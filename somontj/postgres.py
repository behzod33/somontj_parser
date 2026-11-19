"""Синхронизация очищенных данных SQLite в PostgreSQL."""

import os
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from typing import Any

from somontj import config, db

try:
    import psycopg  # type: ignore[import-not-found]
    from psycopg import sql  # type: ignore[import-not-found]
except ImportError:  # Даём понятную ошибку только при запуске синхронизации.
    psycopg = None
    sql = None


TABLES = ("ads", "ad_attributes", "sellers", "seller_reviews", "photos")
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SQLITE_TO_POSTGRES = {"INTEGER": "BIGINT", "REAL": "DOUBLE PRECISION", "TEXT": "TEXT"}


class PostgresSyncError(Exception):
    """PostgreSQL недоступен или схема несовместима."""


def connection_url(explicit: str | None = None) -> str:
    """DSN из аргумента или переменной окружения; пароль в текст ошибок не попадает."""
    value = explicit or os.environ.get(config.POSTGRES["dsn_env"], "")
    if not value:
        raise PostgresSyncError(
            f"Не задана строка подключения. Установите {config.POSTGRES['dsn_env']}."
        )
    return value


def _schema_name(value: str) -> str:
    if not IDENTIFIER.fullmatch(value):
        raise PostgresSyncError(f"Недопустимое имя схемы PostgreSQL: {value!r}")
    return value


def _table_definition(
    source: sqlite3.Connection, table: str
) -> tuple[list[tuple[str, str, int]], list[str]]:
    rows = source.execute(f"PRAGMA table_info({table})").fetchall()
    if not rows:
        raise PostgresSyncError(f"В SQLite нет таблицы {table}")
    columns = [(row["name"], row["type"].upper(), row["pk"]) for row in rows]
    primary_key = [name for name, _column_type, pk in sorted(columns, key=lambda item: item[2]) if pk]
    return columns, primary_key


def _qualified(sql_module: Any, schema: str, table: str) -> Any:
    return sql_module.Identifier(schema, table)


def _chunks(items: Iterable[tuple[Any, ...]], size: int) -> Iterable[list[tuple[Any, ...]]]:
    batch: list[tuple[Any, ...]] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _create_table(
    target: Any,
    sql_module: Any,
    source: sqlite3.Connection,
    schema: str,
    table: str,
) -> tuple[list[str], list[str]]:
    columns, primary_key = _table_definition(source, table)
    definitions = []
    for name, sqlite_type, _pk in columns:
        if not IDENTIFIER.fullmatch(name):
            raise PostgresSyncError(f"Недопустимое имя колонки {table}.{name}")
        postgres_type = SQLITE_TO_POSTGRES.get(sqlite_type)
        if postgres_type is None:
            raise PostgresSyncError(f"Неизвестный тип SQLite {sqlite_type!r} в {table}.{name}")
        definitions.append(
            sql_module.SQL("{} {}").format(sql_module.Identifier(name), sql_module.SQL(postgres_type))
        )
    if primary_key:
        definitions.append(
            sql_module.SQL("PRIMARY KEY ({})").format(
                sql_module.SQL(", ").join(sql_module.Identifier(name) for name in primary_key)
            )
        )
    target.execute(
        sql_module.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
            _qualified(sql_module, schema, table),
            sql_module.SQL(", ").join(definitions),
        )
    )
    target.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        """,
        (schema, table),
    )
    existing = {row[0] for row in target.fetchall()}
    for name, sqlite_type, _pk in columns:
        if name not in existing:
            target.execute(
                sql_module.SQL("ALTER TABLE {} ADD COLUMN {} {}").format(
                    _qualified(sql_module, schema, table),
                    sql_module.Identifier(name),
                    sql_module.SQL(SQLITE_TO_POSTGRES[sqlite_type]),
                )
            )
    return [name for name, _column_type, _pk in columns], primary_key


def sync(
    dsn: str,
    schema: str,
    batch_size: int,
) -> dict[str, int]:
    """Upsert очищенных таблиц SQLite. Возвращает число обработанных строк по таблицам."""
    if psycopg is None or sql is None:
        raise PostgresSyncError(
            "Не установлен psycopg. Выполните: python -m pip install -r requirements.txt"
        )
    if batch_size < 1:
        raise PostgresSyncError("Размер пакета должен быть больше нуля")
    schema = _schema_name(schema)

    with db.connect() as source:
        source.row_factory = sqlite3.Row
        try:
            target_connection = psycopg.connect(
                dsn, connect_timeout=int(config.POSTGRES["connect_timeout_sec"])
            )
        except psycopg.Error as error:
            raise PostgresSyncError(f"Не удалось подключиться к PostgreSQL: {error.__class__.__name__}") from error
        counts: dict[str, int] = {}
        try:
            with closing(target_connection), target_connection:
                with target_connection.cursor() as target:
                    target.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
                    for table in TABLES:
                        columns, primary_key = _create_table(target, sql, source, schema, table)
                        if not primary_key:
                            raise PostgresSyncError(f"У таблицы {table} нет первичного ключа")
                        column_ids = sql.SQL(", ").join(sql.Identifier(column) for column in columns)
                        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in columns)
                        updates = [
                            sql.SQL("{} = EXCLUDED.{}").format(
                                sql.Identifier(column), sql.Identifier(column)
                            )
                            for column in columns
                            if column not in primary_key
                        ]
                        action = (
                            sql.SQL("DO UPDATE SET {}").format(sql.SQL(", ").join(updates))
                            if updates
                            else sql.SQL("DO NOTHING")
                        )
                        statement = sql.SQL(
                            "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) {}"
                        ).format(
                            _qualified(sql, schema, table),
                            column_ids,
                            placeholders,
                            sql.SQL(", ").join(sql.Identifier(column) for column in primary_key),
                            action,
                        )
                        values = (
                            tuple(row[column] for column in columns)
                            for row in source.execute(f"SELECT * FROM {table}")
                        )
                        count = 0
                        for batch in _chunks(values, batch_size):
                            target.executemany(statement, batch)
                            count += len(batch)
                        counts[table] = count
        except psycopg.Error as error:
            state = getattr(error, "sqlstate", None)
            suffix = f" (SQLSTATE {state})" if state else ""
            raise PostgresSyncError(
                f"PostgreSQL не выполнил синхронизацию: {error.__class__.__name__}{suffix}"
            ) from error
    return counts
