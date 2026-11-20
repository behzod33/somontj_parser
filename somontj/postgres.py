"""Копия очищенных таблиц SQLite в PostgreSQL.

Таблицы из TABLES переносятся целиком: в одной транзакции старые строки удаляются и записываются
текущие (COPY). Так в PostgreSQL ровно то же, что в SQLite: строки, которые build_clean убрал
при пересборке (например, снятые характеристики), не остаются висеть. Если что-то упало,
транзакция откатывается и в PostgreSQL остаётся прежняя версия.

Драйвер psycopg нужен только здесь, поэтому он загружается при запуске синхронизации:
остальной проект работает без него.
"""

import importlib
import re
import sqlite3
from contextlib import closing
from typing import Any

from somontj import config, db
from somontj.jsonfile import load_json, save_json

TABLES = ("ads", "ad_attributes", "sellers", "seller_reviews", "photos")
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SQLITE_TO_POSTGRES = {"INTEGER": "BIGINT", "REAL": "DOUBLE PRECISION", "TEXT": "TEXT"}


class PostgresSyncError(Exception):
    """PostgreSQL недоступен, драйвер не установлен или схема несовместима."""


def _load_driver() -> Any:
    """Модуль psycopg или понятная ошибка, если он не установлен."""
    try:
        return importlib.import_module("psycopg")
    except ImportError:
        raise PostgresSyncError(
            "Не установлен psycopg. Выполните: .venv\\Scripts\\python -m pip install -r requirements.txt"
        ) from None


# Шаблон файла с данными подключения (создаётся, если файла нет)
SECRETS_TEMPLATE = {
    "host": "localhost",
    "port": 5432,
    "database": "postgres",
    "user": "postgres",
    "password": "",
}


def connection_params() -> tuple[dict[str, Any], str]:
    """Параметры подключения для psycopg.connect и откуда они взяты.

    1. Переменная окружения (имя — postgres.dsn_env в settings.json), если задана.
    2. Иначе файл secrets/postgres.json (paths.postgres_secrets): host, port, database, user, password.
       Если файла нет — создаётся шаблон, который нужно заполнить.
    """
    if config.POSTGRES_DSN:
        return {"conninfo": config.POSTGRES_DSN}, f"переменная {config.POSTGRES['dsn_env']}"

    path = config.POSTGRES_SECRETS
    if not path.exists():
        save_json(SECRETS_TEMPLATE, path)
        raise PostgresSyncError(f"Создан файл {path}. Впишите в него данные подключения и запустите снова.")
    saved = load_json(path)
    missing = [key for key in SECRETS_TEMPLATE if not saved.get(key)]
    if missing:
        raise PostgresSyncError(f"В {path} не заполнено: {', '.join(missing)}")
    params = {
        "host": str(saved["host"]),
        "port": int(saved["port"]),
        "dbname": str(saved["database"]),
        "user": str(saved["user"]),
        "password": str(saved["password"]),
    }
    return params, f"файл {path.relative_to(config.PROJECT_DIR)}"


def check_identifier(value: str, what: str) -> str:
    """Имя схемы или колонки: только латиница, цифры и _, чтобы безопасно подставлять в SQL."""
    if not IDENTIFIER.fullmatch(value):
        raise PostgresSyncError(f"Недопустимое имя {what} PostgreSQL: {value!r}")
    return value


def sqlite_columns(source: sqlite3.Connection, table: str) -> list[tuple[str, str]]:
    """Колонки таблицы SQLite: [(имя, тип PostgreSQL)] в порядке таблицы."""
    rows = source.execute(f"PRAGMA table_info({table})").fetchall()
    if not rows:
        raise PostgresSyncError(f"В SQLite нет таблицы {table}")
    columns = []
    for row in rows:
        name = check_identifier(row["name"], f"колонки {table}")
        postgres_type = SQLITE_TO_POSTGRES.get(row["type"].upper())
        if postgres_type is None:
            raise PostgresSyncError(f"Неизвестный тип SQLite {row['type']!r} в {table}.{name}")
        columns.append((name, postgres_type))
    return columns


def sqlite_primary_key(source: sqlite3.Connection, table: str) -> list[str]:
    """Колонки первичного ключа таблицы SQLite в порядке ключа."""
    rows = source.execute(f"PRAGMA table_info({table})").fetchall()
    key_rows = sorted((row for row in rows if row["pk"]), key=lambda row: row["pk"])
    return [row["name"] for row in key_rows]


def prepare_table(
    cursor: Any,
    sql: Any,
    schema: str,
    table: str,
    columns: list[tuple[str, str]],
    key: list[str],
) -> None:
    """Создаёт таблицу в PostgreSQL, если её нет, и добавляет недостающие колонки."""
    definitions = [
        sql.SQL("{} {}").format(sql.Identifier(name), sql.SQL(column_type))
        for name, column_type in columns
    ]
    if key:
        key_ids = sql.SQL(", ").join(sql.Identifier(name) for name in key)
        definitions.append(sql.SQL("PRIMARY KEY ({})").format(key_ids))
    cursor.execute(
        sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
            sql.Identifier(schema, table),
            sql.SQL(", ").join(definitions),
        )
    )
    cursor.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
        (schema, table),
    )
    existing = {row[0] for row in cursor.fetchall()}
    for name, column_type in columns:
        if name in existing:
            continue
        print(f"  {table}: добавлена колонка {name}")
        cursor.execute(
            sql.SQL("ALTER TABLE {} ADD COLUMN {} {}").format(
                sql.Identifier(schema, table),
                sql.Identifier(name),
                sql.SQL(column_type),
            )
        )


def copy_table(cursor: Any, sql: Any, source: sqlite3.Connection, schema: str, table: str) -> int:
    """Заменяет строки таблицы в PostgreSQL на текущие строки SQLite. Возвращает число строк."""
    columns = sqlite_columns(source, table)
    key = sqlite_primary_key(source, table)
    prepare_table(cursor, sql, schema, table, columns, key)

    column_names = [name for name, _column_type in columns]
    column_ids = sql.SQL(", ").join(sql.Identifier(name) for name in column_names)
    cursor.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(schema, table)))
    copy_statement = sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(schema, table), column_ids)
    select_sql = f"SELECT {', '.join(column_names)} FROM {table}"
    rows_written = 0
    with cursor.copy(copy_statement) as copy:
        for row in source.execute(select_sql):
            copy.write_row(tuple(row))
            rows_written += 1
    return rows_written


def sync(params: dict[str, Any], schema: str) -> dict[str, int]:
    """Переносит таблицы TABLES в схему PostgreSQL одной транзакцией. Возвращает {таблица: строк}.

    params — параметры подключения из connection_params().
    """
    psycopg = _load_driver()
    sql = importlib.import_module("psycopg.sql")
    schema = check_identifier(schema, "схемы")

    with closing(db.connect()) as source:
        try:
            target = psycopg.connect(**params, connect_timeout=int(config.POSTGRES["connect_timeout_sec"]))
        except psycopg.Error as error:
            # Текст ошибки драйвера может содержать части строки подключения — выводим только тип
            raise PostgresSyncError(
                f"Не удалось подключиться к PostgreSQL ({error.__class__.__name__}). "
                "Проверьте сервер, порт, базу, пользователя и пароль."
            ) from None

        counts: dict[str, int] = {}
        try:
            with closing(target), target.transaction(), target.cursor() as cursor:
                cursor.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
                for table in TABLES:
                    counts[table] = copy_table(cursor, sql, source, schema, table)
                    print(f"  {table}: {counts[table]} строк", flush=True)
        except psycopg.Error as error:
            state = getattr(error, "sqlstate", None)
            suffix = f" (SQLSTATE {state})" if state else ""
            raise PostgresSyncError(
                f"PostgreSQL не выполнил синхронизацию, изменения откатаны: {error.__class__.__name__}{suffix}"
            ) from None
    return counts
