"""Пути и чтение файлов разведки в data/recon/."""

from pathlib import Path
from typing import Any

from somontj import config
from somontj.jsonfile import load_json


def items_page_path(rubric_id: int, page: int) -> Path:
    """Файл одной страницы списка объявлений рубрики."""
    return config.RECON_DIR / f"items_rubric{rubric_id}_page{page}.json"


def load_saved_items(rubric_id: int) -> list[dict[str, Any]]:
    """Читает все сохранённые страницы рубрики и убирает дубли по id (оставляет первое вхождение)."""
    page_files = sorted(config.RECON_DIR.glob(f"items_rubric{rubric_id}_page*.json"))
    if not page_files:
        raise FileNotFoundError(
            f"Нет файлов рубрики {rubric_id} в {config.RECON_DIR}. Сначала: python -m scripts.recon_rubric",
        )

    unique_items: dict[int, dict[str, Any]] = {}
    for path in page_files:
        for item in load_json(path)["results"]:
            unique_items.setdefault(item["id"], item)
    return list(unique_items.values())
