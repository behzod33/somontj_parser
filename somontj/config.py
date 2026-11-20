"""Настройки проекта. Значения хранятся в settings/settings.json, здесь только чтение и проверка.

Имена ниже — те же, что использует весь код (config.DB_PATH, config.REQUEST_DELAY_SEC …).
Чтобы поменять настройку, правьте settings/settings.json, а не этот файл.
"""

import json
import os
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PROJECT_DIR / "settings" / "settings.json"


def _load_settings() -> dict[str, Any]:
    assert SETTINGS_PATH.exists(), f"Нет файла настроек {SETTINGS_PATH}"
    return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))


SETTINGS = _load_settings()


def _path(key: str) -> Path:
    """Путь из раздела paths (относительно корня проекта)."""
    return PROJECT_DIR / SETTINGS["paths"][key]


# Пути
DATA_DIR = _path("data_dir")
RECON_DIR = _path("recon_dir")
AUTH_RECON_DIR = _path("auth_recon_dir")
PHOTOS_DIR = _path("photos_dir")
DB_PATH = _path("db_path")
SECRETS_DIR = _path("secrets_dir")  # сессия аккаунта; в git не попадает
SESSION_PATH = _path("session_path")
TELEGRAM_SECRETS = _path("telegram_secrets")  # токен бота и id чата; в git не попадает
POSTGRES_SECRETS = _path("postgres_secrets")  # данные подключения к PostgreSQL; в git не попадает
TELEGRAM = SETTINGS["telegram"]
POSTGRES = SETTINGS["postgres"]
FILTERS_DIR = _path("filters_dir")
DEFAULT_FILTERS_FILE = _path("default_filters_file")
DEFAULT_FILTERS_URL = SETTINGS["paths"]["default_filters_url"]
DISTRICTS_FILE = _path("districts_file")
WEB_HISTORY_DB = _path("web_history_db")  # история мини-сайта: поиски и просмотренные объявления

# Сайт и запросы
SITE_URL = SETTINGS["site"]["url"]
API_URL = SITE_URL + SETTINGS["site"]["api_path"]
USER_AGENT = SETTINGS["requests"]["user_agent"]
REQUEST_DELAY_SEC = float(SETTINGS["requests"]["delay_sec"])  # пауза между любыми двумя запросами
REQUEST_TIMEOUT_SEC = float(SETTINGS["requests"]["timeout_sec"])
MAX_RETRIES = int(SETTINGS["requests"]["max_retries"])
MAX_RETRY_AFTER_SEC = float(SETTINGS["requests"]["max_retry_after_sec"])  # предел паузы по Retry-After (429)
# Подставлять сохранённую сессию (secrets/) в обычные запросы к сайту: cf_clearance снимает 429 Cloudflare
USE_SAVED_SESSION = bool(SETTINGS["requests"]["use_saved_session"])

# Ограничения API, найденные при разведке
PAGE_SIZE = int(SETTINGS["api_limits"]["page_size"])  # максимум объявлений на странице списка
MAX_RESULTS_PER_QUERY = int(SETTINGS["api_limits"]["max_results_per_query"])  # дальше список отвечает 404
PRICE_SEARCH_MAX = int(SETTINGS["api_limits"]["price_search_max"])  # граница цены при делении рубрики

# Сбор
DEFAULT_RUBRIC_ID = int(SETTINGS["crawl"]["default_rubric_id"])
COMMIT_EVERY = int(SETTINGS["crawl"]["commit_every"])  # сохранять в БД каждые N записей
PHONE_LIMIT_PER_RUN = int(SETTINGS["contacts"]["phone_limit_per_run"])  # показов телефона за запуск
MAX_REVIEW_PAGES = int(SETTINGS["contacts"]["max_review_pages"])
DEFAULT_PHOTO_SIZE = SETTINGS["photos"]["default_size"]
DB_BUSY_TIMEOUT_SEC = float(SETTINGS["database"]["busy_timeout_sec"])
DB_BUSY_RETRIES = int(SETTINGS["database"]["busy_retries"])
DB_BUSY_RETRY_DELAY_SEC = float(SETTINGS["database"]["busy_retry_delay_sec"])

# Вход в аккаунт: браузер, найденный в системе
BROWSER_ENGINE = SETTINGS["auth"]["browser_engine"]
BROWSER_CHANNEL = SETTINGS["auth"].get("browser_channel")
BROWSER_EXECUTABLE = SETTINGS["auth"].get("browser_executable")
LOGIN_CHECK_EVERY_SEC = float(SETTINGS["auth"]["login_check_every_sec"])
LOGIN_TIMEOUT_MIN = int(SETTINGS["auth"]["login_timeout_min"])
RECON_WAIT_AFTER_ACTION_MS = int(SETTINGS["auth"]["recon_wait_after_action_ms"])

# Очистка
CITY_CENTER_TOLERANCE_DEG = float(SETTINGS["cleaning"]["city_center_tolerance_deg"])
SHARED_POINT_MIN_SELLERS = int(SETTINGS["cleaning"]["shared_point_min_sellers"])
PLAUSIBLE = SETTINGS["cleaning"]["plausible"]
LANDMARK_MIN_EVIDENCE = int(SETTINGS["district_landmarks"]["min_evidence"])
LANDMARK_MIN_SHARE = float(SETTINGS["district_landmarks"]["min_share"])
LANDMARK_MIN_LENGTH = int(SETTINGS["district_landmarks"]["min_length"])  # короче — не ориентир («ш», «91»)

# История изменений, дубли, тип автора
TRACKED_FIELDS: list[str] = SETTINGS["changes"]["tracked_fields"]
CARD_FIELDS: set[str] = set(SETTINGS["changes"]["card_fields"])
DUPLICATE_MIN_DESCRIPTION = int(SETTINGS["duplicates"]["min_description_length"])
# Одна квартира в разных объявлениях (settings.json, раздел duplicates)
DUPLICATE_TEXT_AREA_TOLERANCE_PCT = float(SETTINGS["duplicates"]["text_area_tolerance_pct"])
PHOTO_HASHES_PER_AD = int(SETTINGS["duplicates"]["photo_hashes_per_ad"])  # 0 — все фото объявления
PHOTO_HASH_DELAY_SEC = float(SETTINGS["duplicates"]["photo_hash_delay_sec"])  # пауза между превью (CDN фото)
PHOTO_HASH_MAX_DISTANCE = int(SETTINGS["duplicates"]["photo_hash_max_distance"])  # из 64 бит, не больше 7
MIN_MATCHING_PHOTOS = int(SETTINGS["duplicates"]["min_matching_photos"])
GENERIC_PHOTO_MIN_ADS = int(SETTINGS["duplicates"]["generic_photo_min_ads"])
SELLER_KIND = SETTINGS["seller_kind"]

# Разное
FILTER_URL_IGNORED_KEYS = set(SETTINGS["filter_from_url"]["ignored_query_keys"])
RECON = SETTINGS["recon"]
WEB = SETTINGS["web"]

POSTGRES_DSN = os.environ.get(POSTGRES["dsn_env"], "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
