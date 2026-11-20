"""База данных SQLite: схема и подключение.

Два слоя:
- сырой (raw_*, dict_*): ответы сайта как есть. Заполняют скрипты сбора. Из него всегда можно пересобрать чистый слой.
- чистый (ads, ad_attributes, sellers, photos): очищенные данные. Пересобирает scripts/build_clean.py.
"""

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from somontj import config

SCHEMA = """
-- ---------- Сырой слой ----------

-- Объявления: ответ списка и подробной карточки как есть
CREATE TABLE IF NOT EXISTS raw_ads (
    ad_id               INTEGER PRIMARY KEY,
    rubric_id           INTEGER NOT NULL,  -- рубрика, по которой шёл обход
    listing_json        TEXT NOT NULL,     -- объявление из списка /api/items/
    listing_fetched_at  TEXT NOT NULL,
    card_json           TEXT,              -- карточка /api/items/<id>/
    card_fetched_at     TEXT,
    first_seen_at       TEXT NOT NULL,     -- первый обход, где объявление встретилось
    last_seen_at        TEXT NOT NULL,     -- последний обход, где объявление встретилось
    removed_at          TEXT,              -- не найдено при полном обходе рубрики (снято с сайта)
    card_outdated_at    TEXT               -- объявление изменилось после загрузки карточки: перезагрузить
);

-- История изменений объявлений: что поменялось между обходами (заполняет crawl_listing)
CREATE TABLE IF NOT EXISTS raw_ad_changes (
    ad_id       INTEGER NOT NULL,
    changed_at  TEXT NOT NULL,             -- когда обход заметил изменение, UTC
    field       TEXT NOT NULL,             -- price / title / description / raise_dt / images / attrs / city
    old_value   TEXT,
    new_value   TEXT
);
CREATE INDEX IF NOT EXISTS raw_ad_changes_ad_id ON raw_ad_changes (ad_id);

-- Профили продавцов /api/v2/spa/users/<id>/
CREATE TABLE IF NOT EXISTS raw_sellers (
    seller_id     INTEGER PRIMARY KEY,
    profile_json  TEXT,                    -- NULL, если профиль не найден (404)
    fetched_at    TEXT NOT NULL
);

-- Телефоны объявлений /api/items/get_phone/<id>/ (нужна сессия аккаунта, заполняет crawl_contacts)
CREATE TABLE IF NOT EXISTS raw_phones (
    ad_id       INTEGER PRIMARY KEY,
    seller_id   INTEGER,
    phone_json  TEXT,                      -- ответ сайта: phone, permissions; NULL, если 404
    fetched_at  TEXT NOT NULL
);

-- Отзывы о продавцах /api/v2/spa/users/<id>/reviews/ (все страницы, заполняет crawl_contacts)
CREATE TABLE IF NOT EXISTS raw_reviews (
    seller_id     INTEGER PRIMARY KEY,
    reviews_json  TEXT NOT NULL,           -- {"header": ..., "results": [все отзывы со всех страниц]}
    fetched_at    TEXT NOT NULL
);

-- Отправленные уведомления (scripts/notify.py): чтобы не присылать одно и то же дважды
CREATE TABLE IF NOT EXISTS notifications_sent (
    kind     TEXT NOT NULL,                -- new / price_drop / baseline (первый запуск: известные без отправки)
    key      TEXT NOT NULL,                -- new: ad_id; price_drop: ad_id:changed_at
    ad_id    INTEGER,
    sent_at  TEXT NOT NULL,
    PRIMARY KEY (kind, key)
);

-- Журнал обходов списка
CREATE TABLE IF NOT EXISTS crawl_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    rubric_id    INTEGER NOT NULL,
    filters      TEXT,                     -- фильтры обхода, JSON; {} = вся рубрика
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    ads_seen     INTEGER,
    ads_new      INTEGER,
    ads_removed  INTEGER,
    status       TEXT NOT NULL             -- running / done / failed
);

-- Какие объявления найдены в каком обходе (crawl_details и download_photos берут объявления последнего обхода)
CREATE TABLE IF NOT EXISTS crawl_run_ads (
    run_id  INTEGER NOT NULL,
    ad_id   INTEGER NOT NULL,
    PRIMARY KEY (run_id, ad_id)
);

-- Справочник рубрик: всё дерево (заполняет scripts/build_rubrics.py)
CREATE TABLE IF NOT EXISTS dict_rubrics (
    rubric_id       INTEGER PRIMARY KEY,
    parent_id       INTEGER,          -- NULL у верхних рубрик
    level           INTEGER NOT NULL, -- 1 = верхняя (Недвижимость), 2 = Аренда квартир, 3 = 1-комнатные …
    name            TEXT NOT NULL,
    slug            TEXT,
    path            TEXT,             -- nedvizhimost/arenda-kvartir/1-komnatnyie
    adv_count       INTEGER,          -- объявлений на момент обхода
    children_count  INTEGER,          -- сколько подрубрик на сайте; NULL = рубрику ещё не открывали
    fetched_at      TEXT NOT NULL
);

-- Справочник городов /api/locations/
CREATE TABLE IF NOT EXISTS dict_locations (
    city_id    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    slug       TEXT,
    latitude   REAL,
    longitude  REAL
);

-- Расшифровка кодов характеристик (из фильтров рубрики и HTML-страниц)
CREATE TABLE IF NOT EXISTS dict_attr_codes (
    rubric_id  INTEGER NOT NULL,
    attr_key   TEXT NOT NULL,
    label      TEXT NOT NULL,
    code       TEXT NOT NULL,
    text       TEXT NOT NULL,
    source     TEXT NOT NULL,
    PRIMARY KEY (rubric_id, attr_key, code)
);

-- Подписи характеристик (в т.ч. числовых, у которых нет кодов)
CREATE TABLE IF NOT EXISTS dict_attr_labels (
    rubric_id  INTEGER NOT NULL,
    attr_key   TEXT NOT NULL,
    label      TEXT NOT NULL,
    PRIMARY KEY (rubric_id, attr_key)
);

-- ---------- Фото (файлы на диске, заполняет scripts/download_photos.py) ----------

CREATE TABLE IF NOT EXISTS photos (
    image_id       INTEGER PRIMARY KEY,
    ad_id          INTEGER NOT NULL,
    position       INTEGER NOT NULL,       -- порядок в объявлении, 1 — главное
    source_url     TEXT NOT NULL,
    file_path      TEXT NOT NULL,          -- путь от корня проекта: data/photos/<ad_id>/<NN>_<image_id>.jpg
    downloaded_at  TEXT NOT NULL,
    file_md5       TEXT                    -- хеш содержимого файла: одинаковые фото в разных объявлениях
);
CREATE INDEX IF NOT EXISTS photos_ad_id ON photos (ad_id);

-- Отпечатки фото для поиска одной квартиры в разных объявлениях (заполняет scripts/photo_hashes.py).
-- Считаются по превью; сами превью не сохраняются. Планировки (is_flatplan) не учитываются.
CREATE TABLE IF NOT EXISTS photo_hashes (
    image_id   INTEGER PRIMARY KEY,
    ad_id      INTEGER NOT NULL,
    position   INTEGER NOT NULL,           -- порядок в объявлении, 1 — главное
    dhash      TEXT NOT NULL,              -- перцептивный хеш (dHash, 64 бита, 16 hex): похожие фото — близкие хеши
    hashed_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS photo_hashes_ad_id ON photo_hashes (ad_id);

-- ---------- Чистый слой (пересобирает scripts/build_clean.py) ----------

CREATE TABLE IF NOT EXISTS ads (
    ad_id                  INTEGER PRIMARY KEY,
    url                    TEXT NOT NULL,
    rubric_id              INTEGER NOT NULL,
    subrubric_id           INTEGER,
    subrubric_name         TEXT,       -- для аренды квартир: число комнат
    rooms                  INTEGER,    -- число комнат из названия подрубрики («2-комнатные» → 2, «6 и более» → 6)
    area_m2                REAL,       -- площадь; NULL, если не указана или неправдоподобна (см. quality_issues)
    floor                  INTEGER,    -- этаж числом: 0 — цокольный (код сайта 17), 17 — код сайта 170
    price_per_m2           REAL,       -- цена за м² (только при правдоподобной площади)
    quality_issues         TEXT,       -- подозрительные значения через «; » (площадь 0 м², цена за м² 5 …); NULL — нет
    title                  TEXT,
    description            TEXT,
    description_plain      TEXT,       -- описание без эмодзи и ссылок — для моделей
    description_has_tajik  INTEGER,    -- 1 = в описании есть таджикские буквы (ҳ қ ғ ҷ ӣ ӯ)
    price                  INTEGER,    -- NULL, если цены нет или она <= 0
    currency               TEXT,
    price_description      TEXT,
    negotiable_price       INTEGER,    -- 1/0
    exchange               INTEGER,    -- 1/0
    square_meter_price     TEXT,
    city_id                INTEGER,
    city_name              TEXT,
    district_raw           TEXT,       -- как написал автор
    district               TEXT,       -- после технической очистки (район, ориентир или всё вместе)
    district_admin         TEXT,       -- административный район по settings/districts.json (Сино, Шохмансур …)
    district_admin_source  TEXT,       -- откуда: district_field / description / landmark_manual / landmark_auto /
                                       -- ambiguous (несколько районов); NULL — не определён
    latitude               REAL,
    longitude              REAL,
    coords_status          TEXT,       -- exact — точка автора; city_center — центр своего города;
                                       -- shared_point — та же точка у многих разных авторов (заглушка сайта);
                                       -- NULL — координат нет
    coords_is_exact        INTEGER,    -- 1 = точка автора (coords_status = exact), 0 = заглушка
    coords_shared_sellers  INTEGER,    -- у скольких разных авторов в БД ровно эта же точка
    created_at             TEXT,       -- UTC, ГГГГ-ММ-ДД ЧЧ:ММ:СС
    raised_at              TEXT,       -- последнее поднятие, UTC
    last_activity_at       TEXT,       -- позднее из created_at и raised_at — насколько объявление свежее, UTC
    price_first            INTEGER,    -- первая известная цена (из истории изменений)
    price_change_pct       REAL,       -- изменение цены от первой известной, % (минус — снижение)
    price_changes          INTEGER,    -- сколько раз менялась цена
    price_changed_at       TEXT,       -- когда последний раз менялась цена, UTC
    changes_count          INTEGER,    -- сколько изменений всего (цена, текст, фото, характеристики …)
    duplicate_group        INTEGER,    -- одна квартира в разных объявлениях (номер = наименьший ad_id); NULL — одна
    duplicate_count        INTEGER,    -- сколько объявлений в группе
    duplicate_sellers      INTEGER,    -- сколько разных авторов в группе
    duplicate_reason       TEXT,       -- чем связаны: похожие фото, одинаковое описание, одинаковый файл фото
    hit_count              INTEGER,
    phone_hit_count        INTEGER,
    seller_id              INTEGER,
    phone                  TEXT,       -- телефон этого объявления (+992XXXXXXXXX), если загружен
    whatsapp               TEXT,
    viber                  TEXT,
    video_link             TEXT,
    is_top                 INTEGER,
    is_premium             INTEGER,
    is_vip_plus            INTEGER,
    photos_count           INTEGER,    -- сколько фото у объявления на сайте
    photos_downloaded      INTEGER,    -- сколько скачано
    photos_dir             TEXT,       -- папка фото от корня проекта: data/photos/<ad_id>
    has_card               INTEGER,    -- 1 = подробная карточка загружена
    first_seen_at          TEXT,
    last_seen_at           TEXT,
    removed_at             TEXT
);

-- Характеристики в длинном виде: одна строка = одна характеристика объявления
CREATE TABLE IF NOT EXISTS ad_attributes (
    ad_id       INTEGER NOT NULL,
    attr_key    TEXT NOT NULL,
    attr_label  TEXT,
    value_raw   TEXT,                  -- как пришло с сайта (код или число)
    value_text  TEXT,                  -- расшифровка кода; для чисел = value_raw
    PRIMARY KEY (ad_id, attr_key)
);

CREATE TABLE IF NOT EXISTS sellers (
    seller_id        INTEGER PRIMARY KEY,
    name             TEXT,
    company_name     TEXT,
    legal_name       TEXT,
    account_type     TEXT,
    is_business      INTEGER,
    is_company       INTEGER,
    verified         INTEGER,
    has_email        INTEGER,
    joined           TEXT,
    posting_since    TEXT,
    posting_year     INTEGER,
    address          TEXT,
    website          TEXT,
    working_hours    TEXT,
    about            TEXT,             -- «о себе» из профиля
    rating_average   REAL,             -- средняя оценка продавца
    reviews_count    INTEGER,          -- число отзывов (тексты отзывов — на закрытой странице, после входа)
    phone            TEXT,             -- телефон из объявлений продавца (+992XXXXXXXXX); нужен вход в аккаунт
    contact_phone    TEXT,             -- телефон из профиля компании (если указан)
    ads_count        INTEGER,          -- объявлений у продавца на сайте
    has_profile      INTEGER,          -- 1 = профиль загружен
    seller_kind      TEXT,             -- агент / собственник (вероятно) / не определено — по признакам, см. README
    seller_kind_reason TEXT            -- почему так решено
);

-- Отзывы о продавцах: одна строка = один отзыв
CREATE TABLE IF NOT EXISTS seller_reviews (
    review_id      INTEGER PRIMARY KEY,
    seller_id      INTEGER NOT NULL,
    author_name    TEXT,               -- кто оставил отзыв
    created_at     TEXT,               -- дата отзыва ГГГГ-ММ-ДД
    rating         INTEGER,            -- оценка 1–5
    deal_status    TEXT,               -- состоялась ли сделка
    advert_id      INTEGER,            -- объявление, по которому отзыв
    advert_title   TEXT,
    reasons        TEXT,               -- причины оценки, через «; »
    comment        TEXT,               -- текст отзыва
    seller_reply   TEXT                -- ответ продавца
);
"""


CLEAN_TABLES = ["ads", "ad_attributes", "sellers", "seller_reviews"]


def connect() -> sqlite3.Connection:
    """Открывает БД и создаёт таблицы, если их ещё нет."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(config.DB_PATH, timeout=config.DB_BUSY_TIMEOUT_SEC)
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout = {int(config.DB_BUSY_TIMEOUT_SEC * 1000)}")
    connection.executescript(SCHEMA)
    _add_missing_columns(connection)
    return connection


def write_with_retry(connection: sqlite3.Connection, statement: str, parameters: tuple[Any, ...]) -> None:
    """Записывает строку, повторяя только временную блокировку SQLite."""
    for attempt in range(config.DB_BUSY_RETRIES + 1):
        try:
            connection.execute(statement, parameters)
            return
        except sqlite3.OperationalError as error:
            message = str(error).lower()
            if "database is locked" not in message and "database is busy" not in message:
                raise
            if attempt >= config.DB_BUSY_RETRIES:
                raise
            time.sleep(config.DB_BUSY_RETRY_DELAY_SEC)


def _add_missing_columns(connection: sqlite3.Connection) -> None:
    """Добавляет колонки, появившиеся в схеме позже, в уже созданную БД (данные сохраняются)."""
    added_later = [
        ("crawl_runs", "filters", "TEXT"),
        ("raw_ads", "card_outdated_at", "TEXT"),
        ("photos", "file_md5", "TEXT"),
        ("ads", "duplicate_reason", "TEXT"),
    ]
    for table, column, column_type in added_later:
        existing = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")


def last_run_ad_ids(connection: sqlite3.Connection, rubric_id: int) -> tuple[int | None, set[int]]:
    """Объявления последнего успешного обхода рубрики: (номер обхода, id объявлений).

    Если обходов с журналом объявлений ещё нет, возвращает (None, пустое множество).
    """
    row = connection.execute(
        """
        SELECT MAX(r.run_id) AS run_id FROM crawl_runs r
        WHERE r.rubric_id = ? AND r.status = 'done'
          AND EXISTS (SELECT 1 FROM crawl_run_ads a WHERE a.run_id = r.run_id)
        """,
        (rubric_id,),
    ).fetchone()
    run_id = row["run_id"]
    if run_id is None:
        return None, set()
    ad_rows = connection.execute("SELECT ad_id FROM crawl_run_ads WHERE run_id = ?", (run_id,))
    return run_id, {ad_row["ad_id"] for ad_row in ad_rows}


def select_rubric_ads(connection: sqlite3.Connection, rubric_id: int, all_ads: bool) -> list[sqlite3.Row]:
    """Объявления рубрики, которые есть на сайте: последнего обхода (по умолчанию) или все в БД.

    Последний обход = последний crawl_listing этой рубрики, т.е. с его фильтрами.
    """
    rows = connection.execute(
        """
        SELECT ad_id, listing_json, card_json, card_outdated_at FROM raw_ads
        WHERE rubric_id = ? AND removed_at IS NULL
        ORDER BY ad_id DESC
        """,
        (rubric_id,),
    ).fetchall()
    if all_ads:
        print(f"Объявления: все в БД по рубрике {rubric_id} — {len(rows)}")
        return rows
    run_id, run_ads = last_run_ad_ids(connection, rubric_id)
    if run_id is None:
        print(f"Обходов с журналом объявлений нет — берём все в БД по рубрике {rubric_id}: {len(rows)}")
        return rows
    selected = [row for row in rows if row["ad_id"] in run_ads]
    print(f"Объявления: последнего обхода №{run_id} — {len(selected)} (всего в БД по рубрике: {len(rows)})")
    return selected


def ad_images(row: sqlite3.Row) -> list[dict[str, Any]]:
    """Список фото объявления: из карточки, если она есть и не устарела, иначе из списка (он свежее).

    row — строка из select_rubric_ads (listing_json, card_json, card_outdated_at).
    """
    card_is_current = row["card_json"] is not None and row["card_outdated_at"] is None
    source_json = row["card_json"] if card_is_current else row["listing_json"]
    return json.loads(source_json).get("images") or []


def now_utc() -> str:
    """Текущее время UTC строкой ГГГГ-ММ-ДД ЧЧ:ММ:СС."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_days_ago(days: int) -> str:
    """Время UTC N дней назад строкой ГГГГ-ММ-ДД ЧЧ:ММ:СС."""
    return utc_hours_ago(days * 24)


def utc_hours_ago(hours: float) -> str:
    """Время UTC N часов назад строкой ГГГГ-ММ-ДД ЧЧ:ММ:СС."""
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def to_json_text(value: Any) -> str:
    """JSON для хранения в БД (русские буквы как есть)."""
    return json.dumps(value, ensure_ascii=False)
