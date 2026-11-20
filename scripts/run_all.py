"""ОТЧЁТ — полный запуск всех этапов подряд.

Этапы:
    1. crawl_listing    — список объявлений по фильтру и справочники
    2. crawl_details    — карточки объявлений и профили продавцов
    3. crawl_contacts   — телефоны (нужна сессия аккаунта, до 50 за запуск) и отзывы о продавцах
    4. download_photos  — фото в data/photos/, пути в БД
    5. photo_hashes     — отпечатки фото: одна квартира в разных объявлениях (нужен Pillow из .venv)
    6. build_clean      — очистка и сборка чистых таблиц
    7. notify           — уведомления в Telegram о новых и подешевевших (если настроен secrets/telegram.json)
    8. sync_postgres    — копия очищенных таблиц в PostgreSQL (только с --postgres)

Фильтр: по умолчанию filters/default.json (формат и параметры — в somontj/filters.py).
Он применяется на этапе 1; этапы 2 и 3 берут только объявления, найденные этим обходом.

Каждый этап можно прервать и запустить снова — он продолжит с того, что ещё не сделано.
Если этап упал, следующие не запускаются.

Запуск из корня проекта:
    python -m scripts.run_all                                              # фильтр по умолчанию
    python -m scripts.run_all --limit 10                                   # проба: 10 объявлений
    python -m scripts.run_all --filters-file filters/all_rubric_217.json   # вся рубрика 217 (~17 ч)
    python -m scripts.run_all --price-max 4000 --skip-photos               # default.json + своя цена, без фото
"""

import argparse
import importlib.util
import subprocess
import sys

from somontj import config, filters


def run_stage(module: str, extra_args: list[str]) -> None:
    """Запускает один этап как отдельный процесс и ждёт его окончания."""
    print(f"\n========== {module} {' '.join(extra_args)} ==========", flush=True)
    subprocess.run([sys.executable, "-m", module, *extra_args], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Полный запуск всех этапов")
    parser.add_argument("--skip-photos", action="store_true", help="не скачивать фото")
    parser.add_argument("--skip-contacts", action="store_true", help="не собирать телефоны и отзывы")
    parser.add_argument("--skip-notify", action="store_true", help="не отправлять уведомления в Telegram")
    parser.add_argument(
        "--skip-photo-hashes",
        action="store_true",
        help="не считать отпечатки фото (поиск одной квартиры в разных объявлениях)",
    )
    parser.add_argument(
        "--postgres",
        action="store_true",
        help="после очистки синхронизировать данные в PostgreSQL через POSTGRES_DSN",
    )
    parser.add_argument("--limit", type=int, default=None, help="сколько объявлений обработать на этапах 2 и 3")
    filters.add_filter_arguments(parser)
    args = parser.parse_args()
    rubric_id, user_filters, filters_source = filters.resolve(args)
    print(f"Фильтр: {filters_source}")
    print(f"Рубрика: {rubric_id}; фильтры: {filters.describe(user_filters)}", flush=True)

    rubric_args = ["--rubric", str(rubric_id)]
    limit_args = ["--limit", str(args.limit)] if args.limit else []
    # Этапу 1 передаём уже собранные фильтры явно, чтобы все этапы работали с одной и той же рубрикой
    listing_args = rubric_args + ["--no-filters-file"] + filters.filters_to_cli(user_filters)

    run_stage("scripts.crawl_listing", listing_args)
    run_stage("scripts.crawl_details", rubric_args + limit_args)
    if not args.skip_contacts:
        contacts_args = rubric_args + limit_args
        if not config.SESSION_PATH.exists():
            print("Нет сессии аккаунта — телефоны пропускаются (вход: .venv\\Scripts\\python -m scripts.login)")
            contacts_args.append("--skip-phones")
        run_stage("scripts.crawl_contacts", contacts_args)
    if not args.skip_photos:
        run_stage("scripts.download_photos", rubric_args + limit_args)
    if not args.skip_photo_hashes:
        if importlib.util.find_spec("PIL") is not None:
            run_stage("scripts.photo_hashes", rubric_args + limit_args)
        else:
            print("Нет Pillow — отпечатки фото пропускаются (запуск через .venv\Scripts\python)", flush=True)
    run_stage("scripts.build_clean", [])
    if not args.skip_notify and config.TELEGRAM["enabled"]:
        telegram_configured = config.TELEGRAM_SECRETS.exists() or bool(config.TELEGRAM_BOT_TOKEN)
        if telegram_configured:
            run_stage("scripts.notify", rubric_args)
        else:
            print(
                "Уведомления в Telegram не настроены "
                "(нет secrets/telegram.json и TELEGRAM_BOT_TOKEN) — пропускаются",
                flush=True,
            )
    if args.postgres:
        run_stage("scripts.sync_postgres", [])
    print("\nOK: все этапы выполнены", flush=True)


if __name__ == "__main__":
    main()
