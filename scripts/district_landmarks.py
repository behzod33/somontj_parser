"""ОТЧЁТ — ориентиры → район по данным (landmarks_auto в settings/districts.json).

Идея: авторы часто пишут ориентир вместе с районом («Шохмансур садбарг», «Сино зарафшон»). Если ориентир в поле
«Район» других объявлений почти всегда стоит рядом с одним и тем же районом, объявления с одним этим ориентиром
относятся к тому же району.

Правило (пороги — settings/settings.json, раздел district_landmarks):
    ориентир = поле «Район» после очистки у объявлений, где район не определился по названию и описанию;
    совместные упоминания = объявления, где этот ориентир стоит в поле «Район» вместе с названием ровно одного района;
    ориентир → район, если совместных упоминаний ≥ min_evidence и за один район ≥ min_share из них;
    ориентиры короче min_length (одна буква, двузначное число) не берутся.
Спорные ориентиры (голоса делятся) не назначаются — их можно задать вручную в landmarks_manual.

Запуск из корня проекта (после build_clean):
    python -m scripts.district_landmarks           # только показать предложения
    python -m scripts.district_landmarks --apply   # записать в districts.json (копия — districts.json.bak)
Затем: python -m scripts.build_clean
"""

import argparse
import shutil
import sqlite3
from collections import Counter
from typing import Any

from somontj import config, db, districts
from somontj.jsonfile import save_json

SHOW_TOP = 40


def suggest_for_city(connection: sqlite3.Connection, city_id: int, city_rules: dict[str, Any]) -> dict[str, Any]:
    """Предложения по городу: mapping (ориентир → район), evidence (доказательства), disputed (спорные),
    unresolved_ads (объявлений без района по названию и описанию), covered_ads (из них закрыто ориентирами)."""
    field_patterns = city_rules["field"]
    text_patterns = city_rules["text"]

    rows = connection.execute(
        "SELECT district, title, description FROM ads WHERE city_id = ? AND district IS NOT NULL",
        (city_id,),
    ).fetchall()
    evidence_texts: list[tuple[str, str]] = []
    unresolved: Counter[str] = Counter()
    for row in rows:
        field_text = districts.prepare(row["district"])
        in_field = {name for name, pattern in field_patterns.items() if pattern.search(field_text)}
        if len(in_field) == 1:
            evidence_texts.append((field_text, in_field.pop()))
            continue
        if in_field:
            continue  # несколько районов в поле — не ориентир
        full_text = districts.prepare(f"{row['title'] or ''} {row['description'] or ''}")
        in_text = {name for name, pattern in text_patterns.items() if pattern.search(full_text)}
        if not in_text:
            unresolved[field_text] += 1

    mapping: dict[str, str] = {}
    evidence: dict[str, str] = {}
    disputed: list[tuple[str, int, Counter[str]]] = []
    covered_ads = 0
    for landmark, ads_count in unresolved.most_common():
        if len(landmark) < config.LANDMARK_MIN_LENGTH:
            continue  # одна буква или двузначное число — слишком общо, совпадёт где угодно
        pattern = districts.word_pattern(landmark)
        votes = Counter(district for text, district in evidence_texts if pattern.search(text))
        total = sum(votes.values())
        if total < config.LANDMARK_MIN_EVIDENCE:
            continue
        best, best_votes = votes.most_common(1)[0]
        if best_votes / total >= config.LANDMARK_MIN_SHARE:
            mapping[landmark] = best
            evidence[landmark] = f"{best_votes} из {total} совместных упоминаний; объявлений с ориентиром: {ads_count}"
            covered_ads += ads_count
        else:
            disputed.append((landmark, ads_count, votes))
    return {
        "mapping": mapping,
        "evidence": evidence,
        "disputed": disputed,
        "unresolved_ads": sum(unresolved.values()),
        "covered_ads": covered_ads,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Ориентиры → район по данным")
    parser.add_argument("--apply", action="store_true", help="записать landmarks_auto в settings/districts.json")
    args = parser.parse_args()

    connection = db.connect()
    rules = districts.load_rules()
    data = districts.load_file()
    print(
        f"Пороги: совместных упоминаний ≥ {config.LANDMARK_MIN_EVIDENCE}, "
        f"за один район ≥ {config.LANDMARK_MIN_SHARE:.0%}, длина ориентира ≥ {config.LANDMARK_MIN_LENGTH}\n",
    )

    for city_id, city_rules in rules.items():
        city = data["cities"][str(city_id)]
        result = suggest_for_city(connection, city_id, city_rules)
        mapping, evidence, disputed = result["mapping"], result["evidence"], result["disputed"]
        print(f"## {city['city_name']} ({city_id})")
        print(f"Объявлений без района по названию и описанию: {result['unresolved_ads']}")
        print(f"Ориентиров назначено: {len(mapping)}; закрывают объявлений: {result['covered_ads']}")
        for landmark in list(mapping)[:SHOW_TOP]:
            print(f"    «{landmark}» → {mapping[landmark]}  ({evidence[landmark]})")
        print(f"Спорные (не назначены, можно задать в landmarks_manual): {len(disputed)}")
        for landmark, ads_count, votes in disputed[:SHOW_TOP]:
            print(f"    «{landmark}» ({ads_count} объявл.): {dict(votes)}")
        print()
        city["landmarks_auto"] = mapping
        city["landmarks_auto_evidence"] = evidence

    if not args.apply:
        print("Это предложения. Записать: python -m scripts.district_landmarks --apply")
        return
    backup_path = config.DISTRICTS_FILE.with_suffix(".json.bak")
    shutil.copyfile(config.DISTRICTS_FILE, backup_path)
    save_json(data, config.DISTRICTS_FILE)
    print(f"Копия прежнего справочника: {backup_path}")
    print(f"Записано: {config.DISTRICTS_FILE}. Дальше: python -m scripts.build_clean")


if __name__ == "__main__":
    main()
