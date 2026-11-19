"""ОТЧЁТ — первый запуск проекта с нуля (например, в копии от scripts.make_copy).

Шаги:
    1. окружение .venv и пакеты из requirements.txt (если .venv ещё нет)
    2. recon_rubric — расшифровка кодов характеристик рубрики (data/recon/codes_rubric<id>.json)
    3. run_all — объявления, карточки, продавцы, фото, очистка; база data/somon.db

Всё, что написано после «--», передаётся в run_all без изменений (фильтр, --limit, --skip-photos и т. д.).
Рубрика для шага 2 берётся из того же фильтра, что и у run_all.

Телефоны требуют входа в аккаунт — его делает сам владелец аккаунта, после установки:
    .venv\\Scripts\\python -m scripts.login

Запуск из корня проекта:
    python -m scripts.setup_project                                  # всё по фильтру по умолчанию
    python -m scripts.setup_project -- --limit 10                    # проба: 10 объявлений
    python -m scripts.setup_project -- --filters-file filters/all_rubric_217.json
    python -m scripts.setup_project --skip-venv --skip-recon -- --skip-photos

Создаёт:
    .venv/                         — окружение Python
    data/recon/                    — файлы разведки рубрики
    data/somon.db, data/photos/    — база и фото (через run_all)
"""

import argparse
import subprocess
import sys
import venv
from pathlib import Path

from somontj import filters

PROJECT_DIR = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_DIR / ".venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe" if sys.platform == "win32" else VENV_DIR / "bin" / "python"


def run_step(command: list[str]) -> None:
    """Запускает шаг отдельным процессом из корня проекта и ждёт его окончания."""
    print(f"\n========== {' '.join(command[1:])} ==========", flush=True)
    subprocess.run(command, cwd=PROJECT_DIR, check=True)


def create_venv() -> None:
    """Создаёт .venv и ставит пакеты из requirements.txt. Существующее окружение не трогает."""
    if VENV_PYTHON.exists():
        print(f"Окружение уже есть: {VENV_DIR}")
        return
    print(f"Создаётся окружение: {VENV_DIR}", flush=True)
    venv.create(VENV_DIR, with_pip=True)
    run_step([str(VENV_PYTHON), "-m", "pip", "install", "-r", "requirements.txt"])


def rubric_of_run_all(run_all_args: list[str]) -> int:
    """Рубрика, с которой будет работать run_all при тех же аргументах."""
    parser = argparse.ArgumentParser(add_help=False)
    filters.add_filter_arguments(parser)
    filter_args, _other_args = parser.parse_known_args(run_all_args)
    rubric_id, _user_filters, _source = filters.resolve(filter_args)
    return rubric_id


def main() -> None:
    own_args = sys.argv[1:]
    run_all_args: list[str] = []
    if "--" in own_args:
        split_at = own_args.index("--")
        run_all_args = own_args[split_at + 1:]
        own_args = own_args[:split_at]

    parser = argparse.ArgumentParser(
        description="Первый запуск проекта: окружение, справочники, база. Аргументы run_all — после «--»",
    )
    parser.add_argument("--skip-venv", action="store_true", help="не создавать .venv, работать текущим Python")
    parser.add_argument("--skip-recon", action="store_true", help="не расшифровывать коды рубрики (шаг 2)")
    args = parser.parse_args(own_args)

    assert sys.version_info >= (3, 11), f"Нужен Python 3.11+, сейчас {sys.version.split()[0]}"

    python = sys.executable
    if not args.skip_venv:
        create_venv()
        python = str(VENV_PYTHON)
    print(f"Python для шагов: {python}")

    rubric_id = rubric_of_run_all(run_all_args)
    print(f"Рубрика: {rubric_id}; аргументы run_all: {' '.join(run_all_args) or '(нет — фильтр по умолчанию)'}")

    if not args.skip_recon:
        run_step([python, "-m", "scripts.recon_rubric", "--rubric", str(rubric_id)])
    run_step([python, "-m", "scripts.run_all", *run_all_args])

    print("\nOK: проект готов. Мини-сайт: python -m scripts.web → http://127.0.0.1:8000")
    print("Телефоны: войти в аккаунт (.venv\\Scripts\\python -m scripts.login) и снова запустить run_all")


if __name__ == "__main__":
    main()
