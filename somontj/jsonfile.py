"""Чтение и запись JSON в читаемом виде.

Правила записи:
- каждая пара «ключ: значение» на своей строке, отступ 2 пробела;
- вложенные объекты раскрыты на несколько строк;
- простые списки (только числа, строки, true/false/null) в одну строку: [22, 120];
- русские буквы пишутся как есть, без \\uXXXX.
"""

import json
from pathlib import Path
from typing import Any

INDENT = "  "


def _is_simple(value: Any) -> bool:
    """Простое значение: не словарь и не список."""
    return value is None or isinstance(value, (str, int, float, bool))


def to_readable_text(value: Any, level: int = 0) -> str:
    """Превращает значение в читаемый JSON-текст."""
    inner_indent = INDENT * (level + 1)
    closing_indent = INDENT * level

    if isinstance(value, dict):
        if not value:
            return "{}"
        lines: list[str] = []
        for key, item in value.items():
            key_text = json.dumps(str(key), ensure_ascii=False)
            item_text = to_readable_text(item, level + 1)
            lines.append(f"{inner_indent}{key_text}: {item_text}")
        return "{\n" + ",\n".join(lines) + "\n" + closing_indent + "}"

    if isinstance(value, list):
        list_is_simple = all(_is_simple(item) for item in value)
        if list_is_simple:
            return json.dumps(value, ensure_ascii=False)
        lines = [inner_indent + to_readable_text(item, level + 1) for item in value]
        return "[\n" + ",\n".join(lines) + "\n" + closing_indent + "]"

    return json.dumps(value, ensure_ascii=False)


def save_json(value: Any, path: Path) -> None:
    """Записывает значение в файл в читаемом виде."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_readable_text(value) + "\n", encoding="utf-8")


def load_json(path: Path) -> Any:
    """Читает JSON-файл."""
    return json.loads(path.read_text(encoding="utf-8"))
