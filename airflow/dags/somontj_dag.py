"""DAG Airflow: автоматический сбор somon.tj по расписанию.

Те же этапы, что у scripts/run_all.py, но каждый — отдельная задача: в Airflow видно, на каком шаге
упало, и перезапускается только этот шаг. Все этапы сами продолжают с того, что ещё не сделано.

    crawl_listing → crawl_details → crawl_contacts → download_photos → photo_hashes → build_clean
        → notify → sync_postgres

Настройки — settings/settings.json, раздел airflow: расписание (cron, UTC), файл фильтра,
какие необязательные этапы включены, повторы и таймаут. Код DAG менять не нужно.

Пути — переменные окружения процесса Airflow:
    SOMONTJ_PROJECT_DIR — корень проекта (по умолчанию — на два уровня выше этого файла,
                          если папка dags Airflow указывает на airflow/dags проекта);
    SOMONTJ_PYTHON      — Python проекта с пакетами из requirements.txt
                          (по умолчанию <проект>/.venv/bin/python, его создаёт scripts.setup_project).

Одновременно идёт только один запуск (max_active_runs=1): этапы пишут в одну БД SQLite.
Подробно: docs/airflow.md.
"""

import json
import os
import shlex
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from airflow.sdk import DAG  # Airflow 3
except ImportError:
    from airflow import DAG  # Airflow 2

try:
    from airflow.providers.standard.operators.bash import BashOperator  # Airflow 3
except ImportError:
    from airflow.operators.bash import BashOperator  # Airflow 2

PROJECT_DIR = Path(os.environ.get("SOMONTJ_PROJECT_DIR", Path(__file__).resolve().parents[2]))
PYTHON = os.environ.get("SOMONTJ_PYTHON", str(PROJECT_DIR / ".venv" / "bin" / "python"))

SETTINGS = json.loads((PROJECT_DIR / "settings" / "settings.json").read_text(encoding="utf-8"))
AIRFLOW = SETTINGS["airflow"]
SESSION_PATH = SETTINGS["paths"]["session_path"]
TELEGRAM_SECRETS = SETTINGS["paths"]["telegram_secrets"]


def filter_rubric(filters_file: str) -> int:
    """Рубрика из файла фильтра; если файла нет или в нём нет rubric — рубрика по умолчанию."""
    path = PROJECT_DIR / filters_file
    default_rubric = int(SETTINGS["crawl"]["default_rubric_id"])
    if not path.exists():
        return default_rubric
    rubric = json.loads(path.read_text(encoding="utf-8")).get("rubric")
    return rubric if isinstance(rubric, int) else default_rubric


FILTERS_FILE = AIRFLOW["filters_file"]
RUBRIC = str(filter_rubric(FILTERS_FILE))

# Начало каждой команды: строгий режим bash, корень проекта (пути в settings.json — от него), UTF-8 в выводе
SHELL_START = (
    "set -euo pipefail; "
    f"cd {shlex.quote(str(PROJECT_DIR))}; "
    "export PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1; "
)


def run_module(*module_and_args: str) -> str:
    """Запуск этапа: <Python проекта> -m <модуль> <аргументы>."""
    arguments = " ".join(shlex.quote(part) for part in module_and_args)
    return f"{shlex.quote(PYTHON)} -m {arguments}"


# Телефоны — только при сохранённой сессии аккаунта (вход делает владелец: scripts.login), иначе только отзывы
CONTACTS = (
    f"if [ -f {shlex.quote(SESSION_PATH)} ]; then {run_module('scripts.crawl_contacts', '--rubric', RUBRIC)}; "
    "else echo 'Нет сессии аккаунта — телефоны пропускаются'; "
    f"{run_module('scripts.crawl_contacts', '--rubric', RUBRIC, '--skip-phones')}; fi"
)
# Уведомления — только если Telegram настроен (файл secrets/telegram.json или TELEGRAM_BOT_TOKEN)
NOTIFY = (
    f'if [ -f {shlex.quote(TELEGRAM_SECRETS)} ] || [ -n "${{TELEGRAM_BOT_TOKEN:-}}" ]; then '
    f"{run_module('scripts.notify', '--rubric', RUBRIC)}; "
    "else echo 'Telegram не настроен — уведомления пропускаются'; fi"
)

# Этапы по порядку: (id задачи, команда, включён ли)
STAGES = [
    ("crawl_listing", run_module("scripts.crawl_listing", "--filters-file", FILTERS_FILE), True),
    ("crawl_details", run_module("scripts.crawl_details", "--rubric", RUBRIC), True),
    ("crawl_contacts", CONTACTS, AIRFLOW["contacts"]),
    ("download_photos", run_module("scripts.download_photos", "--rubric", RUBRIC), AIRFLOW["photos"]),
    ("photo_hashes", run_module("scripts.photo_hashes", "--rubric", RUBRIC), AIRFLOW["photo_hashes"]),
    ("build_clean", run_module("scripts.build_clean"), True),
    ("notify", NOTIFY, AIRFLOW["notify"]),
    ("sync_postgres", run_module("scripts.sync_postgres"), AIRFLOW["postgres"]),
]

DEFAULT_ARGS = {
    "owner": "somontj",
    "retries": int(AIRFLOW["retries"]),
    "retry_delay": timedelta(minutes=float(AIRFLOW["retry_delay_min"])),
    "execution_timeout": timedelta(hours=float(AIRFLOW["stage_timeout_hours"])),
}

with DAG(
    dag_id=AIRFLOW["dag_id"],
    description=f"Сбор somon.tj: рубрика {RUBRIC}, фильтр {FILTERS_FILE}",
    schedule=AIRFLOW["schedule"],
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["somontj"],
) as dag:
    previous = None
    for task_id, command, enabled in STAGES:
        if not enabled:
            continue
        task = BashOperator(task_id=task_id, bash_command=SHELL_START + command)
        if previous is not None:
            previous >> task
        previous = task
