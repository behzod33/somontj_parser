"""Переписывает JSON-файлы в читаемом виде (правила — в somontj/jsonfile.py).

Содержимое не меняется: после записи файл читается заново и сравнивается с исходным.

Запуск из корня проекта:
    python -m scripts.prettify_json                  # все *.json в data/recon/
    python -m scripts.prettify_json путь/к/файлу.json
"""

import argparse
from pathlib import Path

from somontj import config
from somontj.jsonfile import load_json, save_json


def main() -> None:
    parser = argparse.ArgumentParser(description="Переформатирование JSON")
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()

    paths = args.paths or sorted(config.RECON_DIR.rglob("*.json"))
    for path in paths:
        original = load_json(path)
        save_json(original, path)
        assert load_json(path) == original, f"Содержимое изменилось после записи: {path}"
        print(f"OK: {path}")


if __name__ == "__main__":
    main()
