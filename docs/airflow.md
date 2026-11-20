# Автоматический запуск в Airflow

DAG: [airflow/dags/somontj_dag.py](../airflow/dags/somontj_dag.py). Каждый этап сбора — отдельная задача:

```
crawl_listing → crawl_details → crawl_contacts → download_photos → photo_hashes → build_clean → notify → sync_postgres
```

- В Airflow видно, на каком шаге упало; перезапускается только этот шаг. Этапы сами продолжают с того, что не сделано.
- Одновременно идёт только один запуск (`max_active_runs=1`): все этапы пишут в одну БД SQLite.
- Пропущенные запуски не догоняются (`catchup=False`).

Airflow работает только на Linux (сервер, WSL или Docker). Под Windows он не запускается.

## Настройки

`settings/settings.json`, раздел `airflow`. Код DAG менять не нужно, Airflow перечитывает файл сам.

| Ключ | Что задаёт |
|---|---|
| `dag_id` | имя DAG в Airflow |
| `schedule` | расписание cron, **время UTC** (Душанбе = UTC+5). `0 1,7,13 * * *` — в 6:00, 12:00 и 18:00 по Душанбе |
| `filters_file` | файл фильтра выборки; рубрика берётся из него |
| `contacts`, `photos`, `photo_hashes`, `notify`, `postgres` | включён ли этап (`true` / `false`) |
| `retries`, `retry_delay_min` | сколько раз и через сколько минут повторять упавший этап |
| `stage_timeout_hours` | предел времени одного этапа |

Без условий:
- телефоны собираются, только если есть сессия аккаунта (`secrets/somon_session.json`), иначе — только отзывы;
- уведомления уходят, только если Telegram настроен (`secrets/telegram.json` или `TELEGRAM_BOT_TOKEN`);
- `sync_postgres` при `"postgres": true` требует `secrets/postgres.json` (или `POSTGRES_DSN`), иначе задача падает.

## Установка на Linux

1. Проект без данных — лёгкая копия (на Windows):
   ```
   python -m scripts.make_copy ..\somontj_parser_copy --zip
   ```
   Перенести архив на сервер и распаковать, например в `/opt/somontj_parser`.

2. Окружение проекта и первая выгрузка (на сервере, из корня проекта):
   ```bash
   python3 -m scripts.setup_project -- --limit 10
   ```
   Создаёт `.venv` (`.venv/bin/python`) с пакетами из `requirements.txt`.

3. Секреты — скопировать вручную в `secrets/` (в копию они не попадают):
   - `somon_session.json` — сессия аккаунта (для телефонов);
   - `postgres.json` — подключение к PostgreSQL. `"host": "localhost"` значит «этот же сервер»;
   - `telegram.json` — бот Telegram (или переменные `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`).

4. Airflow — в своём отдельном окружении, не в `.venv` проекта
   ([официальная установка](https://airflow.apache.org/docs/apache-airflow/stable/installation/installing-from-pypi.html)):
   ```bash
   python3 -m venv ~/airflow-venv
   ~/airflow-venv/bin/pip install "apache-airflow==<версия>" --constraint "<файл constraints для версии и Python>"
   ```

5. Подключить DAG и пути проекта (например, в `~/.bashrc` пользователя, от которого работает Airflow):
   ```bash
   export AIRFLOW__CORE__DAGS_FOLDER=/opt/somontj_parser/airflow/dags
   export SOMONTJ_PROJECT_DIR=/opt/somontj_parser
   export SOMONTJ_PYTHON=/opt/somontj_parser/.venv/bin/python
   ```
   Если в `dags_folder` уже есть другие DAG, вместо этого положить туда ссылку:
   `ln -s /opt/somontj_parser/airflow/dags/somontj_dag.py ~/airflow/dags/`.
   Тогда `SOMONTJ_PROJECT_DIR` обязателен.

6. Запуск:
   ```bash
   ~/airflow-venv/bin/airflow standalone        # веб-интерфейс http://localhost:8080
   ~/airflow-venv/bin/airflow dags test somontj_parser   # один прогон без расписания — проверка
   ```

## Проверено

DAG проверен без Airflow (на заглушках модулей Airflow): собирается из 8 задач в нужном порядке,
синтаксис bash всех команд корректен, модули этапов запускаются с теми же аргументами.
В настоящем Airflow не запускался — на компьютере разработки нет Linux, Docker и WSL.
Код написан под Airflow 2 и Airflow 3 (импорт выбирается сам).
