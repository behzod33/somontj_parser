"""Синхронизирует очищенные данные SQLite в PostgreSQL."""

import argparse

from somontj import config, postgres


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Upsert данных ads/attributes/sellers/reviews/photos в PostgreSQL"
    )
    parser.add_argument(
        "--schema",
        default=str(config.POSTGRES["schema"]),
        help="схема PostgreSQL (по умолчанию из settings.json)",
    )
    args = parser.parse_args()

    try:
        dsn = postgres.connection_url()
        print(
            f"Синхронизация в PostgreSQL: схема {args.schema}; "
            f"строка подключения из {config.POSTGRES['dsn_env']}",
            flush=True,
        )
        counts = postgres.sync(dsn, args.schema, int(config.POSTGRES["batch_size"]))
    except postgres.PostgresSyncError as error:
        raise SystemExit(f"ОШИБКА: {error}") from None
    print("OK: " + ", ".join(f"{table}={count}" for table, count in counts.items()))


if __name__ == "__main__":
    main()
