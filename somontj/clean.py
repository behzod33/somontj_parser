"""Функции очистки значений. Каждая функция — одно правило, описание правила в её документации."""

import re
from datetime import datetime

from somontj import config

# Таджикские буквы → русские: одно и то же название пишут и так, и так («Шоҳмансур» = «Шохмансур»)
TAJIK_TO_RUSSIAN = str.maketrans("ҳҲқҚғҒҷҶӣӢӯӮ", "хХкКгГчЧиИуУ")

# Формат дат сайта: «Thu, 19 Nov 2026 07:02:35 UTC»
SITE_DATETIME_FORMAT = "%a, %d %b %Y %H:%M:%S UTC"


def clean_text(value: object) -> str | None:
    """Текст: убирает пробелы по краям строк, лишние пустые строки и двойные пробелы. Пустой текст → None.

    Переносы строк внутри описания сохраняются.
    """
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or None


def parse_price(value: object) -> int | None:
    """Цена: строка → целое число. Нет цены, не число или <= 0 → None."""
    if value is None:
        return None
    text = str(value).replace(" ", "").replace(",", ".")
    try:
        price = float(text)
    except ValueError:
        return None
    if price <= 0:
        return None
    return round(price)


def parse_site_datetime(value: object) -> str | None:
    """Дата сайта «Thu, 19 Nov 2026 07:02:35 UTC» → «2026-11-19 07:02:35» (UTC). Не разобрать → None."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value), SITE_DATETIME_FORMAT).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def parse_dotted_date(value: object) -> str | None:
    """Дата «19.11.2026» (так сайт отдаёт дату отзыва) → «2026-11-19». Не разобрать → None."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip(), "%d.%m.%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def normalize_district(value: object) -> str | None:
    """Район (свободный текст автора) → единое написание. Только технические правила, без смысловых замен:

    - таджикские буквы → русские (ҳ → х и т.д.);
    - точки, запятые и другие знаки → пробел;
    - «82мкр», «82.Мкр», «82 микрорайон» → «82 мкр»;
    - двойные пробелы и пробелы по краям убираются;
    - регистр: всё строчными, первая буква заглавная («ШОХМАНСУР» → «Шохмансур»).

    Разные названия одного места («И.Сомони» и «Исмоили Сомони») НЕ объединяются: это смысловое решение.
    """
    text = clean_text(value)
    if text is None:
        return None
    text = text.translate(TAJIK_TO_RUSSIAN).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"(\d)\s*(мкрн|мкр|микрорайон)\b", r"\1 мкр", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text[0].upper() + text[1:]


def parse_rooms(subrubric_name: object) -> int | None:
    """Число комнат из названия подрубрики: «2-комнатные» → 2, «6 и более комнат» → 6. Нет числа → None."""
    if not subrubric_name:
        return None
    match = re.match(r"\s*(\d+)", str(subrubric_name))
    return int(match.group(1)) if match else None


EMOJI_PATTERN = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
URL_PATTERN = re.compile(r"https?://\S+|www\.\S+")
TAJIK_LETTERS = re.compile("[ҳҲқҚғҒҷҶӣӢӯӮ]")


def plain_text(value: str | None) -> str | None:
    """Текст для моделей: без эмодзи и ссылок, лишние пробелы убраны (переносы строк сохраняются)."""
    if value is None:
        return None
    without_noise = URL_PATTERN.sub(" ", EMOJI_PATTERN.sub(" ", value))
    return clean_text(without_noise)


def has_tajik_letters(value: str | None) -> int | None:
    """1, если в тексте есть таджикские буквы. Таджикский текст без этих букв так не отличить — это подсказка."""
    if not value:
        return None
    return 1 if TAJIK_LETTERS.search(value) else 0


def parse_area(value: object) -> float | None:
    """Площадь числом; не число → None."""
    try:
        return float(str(value).replace(",", ".")) if value not in (None, "") else None
    except ValueError:
        return None


def parse_floor(value_raw: object, floor_codes: dict[str, str]) -> int | None:
    """Этаж числом. Коды сайта из фильтра: 17 = «Цокольный» → 0, 170 = «17» → 17; остальное — число как есть."""
    if value_raw in (None, ""):
        return None
    text = floor_codes.get(str(value_raw), str(value_raw))
    if not re.search(r"\d", text):
        return 0  # «Цокольный» — единственный код без числа
    return int(re.sub(r"\D", "", text))


def latest_datetime(*values: str | None) -> str | None:
    """Самая поздняя из дат «ГГГГ-ММ-ДД ЧЧ:ММ:СС» (строки такого вида сравниваются как даты)."""
    present = [value for value in values if value]
    return max(present) if present else None


def normalize_phone(value: object) -> str | None:
    """Телефон → «+992XXXXXXXXX». Убирает пробелы, скобки, дефисы.

    Сайт отдаёт телефон строкой «+992…» (проверено). 9 цифр без кода страны → добавляется +992.
    Другое число цифр — оставляется как есть, только цифры с «+».
    """
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    if not digits:
        return None
    if len(digits) == 9:
        digits = "992" + digits
    return "+" + digits


def is_near(latitude: float, longitude: float, center_latitude: float, center_longitude: float) -> bool:
    """Точка совпадает с центром города — значит, координаты-заглушка.

    Допуск — cleaning.city_center_tolerance_deg в settings/settings.json (0,001° ≈ 100 м).
    """
    tolerance = config.CITY_CENTER_TOLERANCE_DEG
    return abs(latitude - center_latitude) < tolerance and abs(longitude - center_longitude) < tolerance


COORDS_EXACT = "exact"
COORDS_CITY_CENTER = "city_center"
COORDS_SHARED_POINT = "shared_point"


def point_key(latitude: float, longitude: float) -> tuple[float, float]:
    """Точка с округлением до 6 знаков (~0,1 м) — чтобы одинаковые точки совпадали."""
    return round(latitude, 6), round(longitude, 6)


def coords_status(
    latitude: float | None,
    longitude: float | None,
    city_center: tuple[float, float] | None,
    shared_sellers: int,
) -> str | None:
    """Тип координат объявления:
        city_center  — совпадают с центром своего города (заглушка);
        shared_point — ровно та же точка у SHARED_POINT_MIN_SELLERS и больше разных авторов (заглушка сайта,
                       когда автор не отметил место; проверено: 1 670 объявлений 456 авторов в одной точке);
        exact        — остальное, точка автора;
        None         — координат нет.
    """
    if latitude is None or longitude is None:
        return None
    if city_center is not None and is_near(latitude, longitude, city_center[0], city_center[1]):
        return COORDS_CITY_CENTER
    if shared_sellers >= config.SHARED_POINT_MIN_SELLERS:
        return COORDS_SHARED_POINT
    return COORDS_EXACT


def to_flag(value: object) -> int | None:
    """True/False → 1/0, None → None."""
    if value is None:
        return None
    return 1 if value else 0
