"""ОТЧЁТ — лёгкая копия проекта: только рабочий код, без данных.

Задача: получить маленькую рабочую копию проекта, например чтобы перенести её на другой компьютер.
В копию попадают только файлы, которые хранятся в git (код, настройки, фильтры, документация).
Не попадают: data/ (база, фото, разведка), secrets/ (сессия, токены), .venv/ и всё, что не в git.

В копии всё создаётся заново одной командой (окружение, справочники, база, фото):
    python -m scripts.setup_project

Запуск из корня проекта:
    python -m scripts.make_copy ..\\somontj_parser_copy          # папка с копией
    python -m scripts.make_copy ..\\somontj_parser_copy --zip    # и zip-архив рядом с ней

Создаёт:
    <папка копии>/...      — файлы проекта из git
    <папка копии>.zip      — архив копии (с --zip)
"""

import argparse
import shutil
import subprocess
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def run_git(*git_args: str) -> str:
    """Запускает git в корне проекта и возвращает его вывод."""
    result = subprocess.run(
        ["git", *git_args],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout


def tracked_files() -> list[str]:
    """Файлы, которые хранятся в git (пути относительно корня проекта)."""
    output = run_git("ls-files", "-z")
    return [path for path in output.split("\0") if path]


def warn_uncommitted() -> None:
    """Предупреждает, если есть изменения не в коммите: в копию попадёт текущая версия файлов."""
    changes = run_git("status", "--porcelain")
    if changes.strip():
        print("Внимание: есть незакоммиченные изменения. В копию попадут файлы в текущем виде,")
        print("а новые файлы, которые ещё не добавлены в git, не попадут:")
        print(changes.rstrip())


def folder_size_kb(folder: Path) -> float:
    """Размер папки в КБ."""
    total_bytes = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
    return total_bytes / 1024


def main() -> None:
    parser = argparse.ArgumentParser(description="Лёгкая копия проекта: только код из git")
    parser.add_argument("target", type=Path, help="папка для копии (не должна существовать или должна быть пустой)")
    parser.add_argument("--zip", action="store_true", help="дополнительно упаковать копию в zip рядом с папкой")
    args = parser.parse_args()

    target = args.target.resolve()
    target_is_inside_project = target == PROJECT_DIR or PROJECT_DIR in target.parents
    assert not target_is_inside_project, f"Папка копии не может быть внутри проекта: {target}"
    target_is_busy = target.exists() and any(target.iterdir())
    assert not target_is_busy, f"Папка {target} не пустая — выберите другую, чтобы ничего не перезаписать"

    warn_uncommitted()
    files = tracked_files()
    copied = 0
    for relative_path in files:
        source = PROJECT_DIR / relative_path
        if not source.exists():
            print(f"Пропущен (удалён, но ещё в git): {relative_path}")
            continue
        destination = target / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied += 1

    print(f"Файлов в git: {len(files)}; скопировано: {copied}")
    print(f"Записано: {target} ({folder_size_kb(target):.0f} КБ)")

    if args.zip:
        archive_path = shutil.make_archive(str(target), "zip", root_dir=target)
        archive_kb = Path(archive_path).stat().st_size / 1024
        print(f"Записано: {archive_path} ({archive_kb:.0f} КБ)")

    print("\nВ копии запустить из её корня:")
    print("    python -m scripts.setup_project                 # всё по фильтру по умолчанию")
    print("    python -m scripts.setup_project -- --limit 10   # проба: 10 объявлений")


if __name__ == "__main__":
    main()
