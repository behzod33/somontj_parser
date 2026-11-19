"""Административный район объявления по справочнику settings/districts.json.

Порядок (первое сработавшее правило):
    1. district_field  — в поле «Район» найден шаблон ровно одного района;
    2. description     — в заголовке или описании «район / р-н / нохияи + название» ровно одного района;
    3. landmark_manual — в поле «Район» найден ориентир из landmarks_manual (заполняется вручную);
    4. landmark_auto   — в поле «Район» найден ориентир из landmarks_auto (выведены из данных, district_landmarks).
Несколько районов сразу — ambiguous (район не ставится).
"""

import json
import re
from typing import Any

from somontj import config
from somontj.clean import TAJIK_TO_RUSSIAN

SOURCE_FIELD = "district_field"
SOURCE_DESCRIPTION = "description"
SOURCE_LANDMARK_MANUAL = "landmark_manual"
SOURCE_LANDMARK_AUTO = "landmark_auto"
SOURCE_AMBIGUOUS = "ambiguous"


def prepare(text: str | None) -> str:
    """Текст для сравнения: таджикские буквы → русские, строчные."""
    return (text or "").translate(TAJIK_TO_RUSSIAN).lower()


def word_pattern(text: str) -> re.Pattern[str]:
    """Шаблон «это слово или фраза целиком» (не часть другого слова или числа)."""
    return re.compile(rf"(?<![а-яё0-9]){re.escape(prepare(text))}(?![а-яё0-9])")


def load_file() -> dict[str, Any]:
    return json.loads(config.DISTRICTS_FILE.read_text(encoding="utf-8"))


def _landmarks(city: dict[str, Any], key: str) -> dict[re.Pattern[str], str]:
    landmarks = city.get(key, {})
    for name, district in landmarks.items():
        assert district in city["districts"], f"{config.DISTRICTS_FILE}: {key}.{name} → неизвестный район {district}"
    return {word_pattern(name): district for name, district in landmarks.items()}


def load_rules() -> dict[int, dict[str, Any]]:
    """Справочник → скомпилированные правила по id города."""
    rules: dict[int, dict[str, Any]] = {}
    for city_id, city in load_file()["cities"].items():
        marker = city["description_marker"]
        field_patterns: dict[str, re.Pattern[str]] = {}
        text_patterns: dict[str, re.Pattern[str]] = {}
        for district, patterns in city["districts"].items():
            name_pattern = "|".join(f"(?:{pattern})" for pattern in patterns)
            field_patterns[district] = re.compile(name_pattern)
            # «район Сино», «р-н Сино», «нохияи Сино», «Сино р-н», «Сино район»
            text_patterns[district] = re.compile(
                rf"{marker}\s*(?:{name_pattern})|(?:{name_pattern})[а-яё]*\s*{marker}",
            )
        rules[int(city_id)] = {
            "districts": list(city["districts"]),
            "field": field_patterns,
            "text": text_patterns,
            "landmarks_manual": _landmarks(city, "landmarks_manual"),
            "landmarks_auto": _landmarks(city, "landmarks_auto"),
        }
    return rules


def _single(found: set[str], source: str) -> tuple[str | None, str | None] | None:
    """Один район → (район, источник); несколько → ambiguous; ни одного → None (смотреть следующее правило)."""
    if len(found) == 1:
        return found.pop(), source
    if len(found) > 1:
        return None, SOURCE_AMBIGUOUS
    return None


def resolve(
    rules: dict[int, dict[str, Any]],
    city_id: int | None,
    district_text: str | None,
    title_and_description: str | None,
) -> tuple[str | None, str | None]:
    """Возвращает (район, откуда взят). Для города без справочника или без совпадений — (None, None)."""
    city_rules = rules.get(city_id) if city_id is not None else None
    if city_rules is None:
        return None, None
    field_text = prepare(district_text)
    full_text = prepare(title_and_description)

    steps = [
        ({name for name, pattern in city_rules["field"].items() if pattern.search(field_text)}, SOURCE_FIELD),
        ({name for name, pattern in city_rules["text"].items() if pattern.search(full_text)}, SOURCE_DESCRIPTION),
        (
            {name for pattern, name in city_rules["landmarks_manual"].items() if pattern.search(field_text)},
            SOURCE_LANDMARK_MANUAL,
        ),
        (
            {name for pattern, name in city_rules["landmarks_auto"].items() if pattern.search(field_text)},
            SOURCE_LANDMARK_AUTO,
        ),
    ]
    for found, source in steps:
        result = _single(found, source)
        if result is not None:
            return result
    return None, None
