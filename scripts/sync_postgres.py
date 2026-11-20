"""ОТЧЁТ — копия очищенных таблиц SQLite в PostgreSQL.

Задача: держать в PostgreSQL ту же версию чистых данных, что и в data/somon.db.
Переносятся таблицы ads, ad_attributes, sellers, seller_reviews и photos (только пути и данные о фото,
сами файлы — нет). Каждая таблица заменяется целиком, всё в одной транзакции (somontj/postgres.py).

Данные подключения — в файле secrets/postgres.json (папка secrets/ в git не попадает):
    {
      "host": "localhost",
      "port": 5432,
      "database": "postgres",
      "user": "postgres",
      "password": "пароль"
    }
Если файла нет, первый запуск создаёт шаблон. Переменная окружения POSTGRES_DSN, если задана, важнее файла.

Запуск из корня проекта (нужен psycopg из requirements.txt):
    .venv\\Scripts\\python -m scripts.sync_postgres
    .venv\\Scripts\\python -m scripts.sync_postgres --schema somontj_test

Пишет: таблицы в схеме PostgreSQL (по умолчанию postgres.schema из settings.json).
"""

import argparse

from somontj import config, postgres


def main() -> None:
    parser = argparse.ArgumentParser(description="Копия очищенных таблиц SQLite в PostgreSQL")
    parser.add_argument(
        "--schema",
        default=str(config.POSTGRES["schema"]),
        help="схема PostgreSQL (по умолчанию из settings.json)",
    )
    args = parser.parse_args()

    try:
        params, source = postgres.connection_params()
        print(f"Схема PostgreSQL: {args.schema}; подключение: {source}", flush=True)
        counts = postgres.sync(params, args.schema)
    except postgres.PostgresSyncError as error:
        raise SystemExit(f"ОШИБКА: {error}") from None
    print("OK: " + ", ".join(f"{table}={count}" for table, count in counts.items()))
    print(f"Записано: PostgreSQL, схема {args.schema}")


if __name__ == "__main__":
    main()
