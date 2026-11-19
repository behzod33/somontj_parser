"""АНАЛИЗ — разведка сайта somon.tj целиком.

Задача: понять устройство сайта: что разрешено robots.txt, сколько объявлений в карте сайта,
какие есть рубрики и города, какие ограничения у API списка объявлений.

Запуск из корня проекта:
    python -m scripts.recon_site

Создаёт файлы в data/recon/:
    robots.txt, sitemap.xml, sitemap-category.xml, rubricator.json, locations.json
"""

import re

from somontj import api, client, config
from somontj.jsonfile import save_json

LOC_PATTERN = re.compile(r"<loc>([^<]+)</loc>")


def step_1_robots() -> None:
    print("## 1. robots.txt")
    text = client.fetch_text(config.SITE_URL + "/robots.txt")
    path = config.RECON_DIR / "robots.txt"
    path.write_text(text, encoding="utf-8")

    allowed_api = [line for line in text.splitlines() if line.startswith("Allow:") and "api" in line]
    print(f"Разрешённых путей API: {len(allowed_api)}")
    for line in allowed_api:
        print("   ", line)
    print(f"Записано: {path}\n")


def step_2_sitemap() -> None:
    print("## 2. Карта сайта")
    index_text = client.fetch_text(config.SITE_URL + "/sitemap.xml")
    (config.RECON_DIR / "sitemap.xml").write_text(index_text, encoding="utf-8")
    sitemap_urls = LOC_PATTERN.findall(index_text)
    advert_sitemaps = [url for url in sitemap_urls if "sitemap-advert" in url]
    print(f"Вложенных карт: {len(sitemap_urls)}, из них с объявлениями: {len(advert_sitemaps)}")

    category_text = client.fetch_text(config.SITE_URL + "/sitemap-category.xml")
    (config.RECON_DIR / "sitemap-category.xml").write_text(category_text, encoding="utf-8")
    print(f"Адресов категорий: {len(LOC_PATTERN.findall(category_text))}")

    # Чтобы не качать все карты (~270 МБ), считаем по первой и последней
    first_count = len(LOC_PATTERN.findall(client.fetch_text(advert_sitemaps[0])))
    last_count = len(LOC_PATTERN.findall(client.fetch_text(advert_sitemaps[-1])))
    estimated_total = first_count * (len(advert_sitemaps) - 1) + last_count
    print(f"Объявлений в карте сайта (оценка): {estimated_total:,}".replace(",", " "))
    print(f"Записано: {config.RECON_DIR / 'sitemap.xml'}, {config.RECON_DIR / 'sitemap-category.xml'}\n")


def step_3_rubricator() -> None:
    print("## 3. Рубрики")
    rubricator = api.get_rubricator()
    path = config.RECON_DIR / "rubricator.json"
    save_json(rubricator, path)

    for rubric in rubricator:
        print(f"    {rubric['id']:>5}  {rubric['path']:<40} {rubric['adv_count']:>7}")

    leaves = api.list_leaf_rubrics(rubricator)
    too_big = [leaf for leaf in leaves if leaf["adv_count"] > config.MAX_RESULTS_PER_QUERY]
    print(f"Верхних рубрик: {len(rubricator)}, конечных: {len(leaves)}")
    print(f"Конечных рубрик больше {config.MAX_RESULTS_PER_QUERY} (их надо делить по цене):")
    for leaf in too_big:
        print(f"    {leaf['id']:>5}  {leaf['path']:<55} {leaf['adv_count']:>7}")
    print(f"Записано: {path}\n")


def step_4_locations() -> None:
    print("## 4. Города")
    locations = api.get_locations()
    path = config.RECON_DIR / "locations.json"
    save_json(locations, path)
    print(f"Городов: {len(locations)}")
    print(f"Записано: {path}\n")


def step_5_api_limits() -> None:
    print("## 5. Ограничения списка объявлений")
    total = api.count_items({})
    print(f"Всего объявлений по API: {total:,}".replace(",", " "))

    last_allowed_page = config.MAX_RESULTS_PER_QUERY // config.PAGE_SIZE
    for page in [last_allowed_page, last_allowed_page + 1]:
        try:
            api.get_items_page(page, {})
            result = "отвечает"
        except client.NotFoundError:
            result = "404"
        print(f"Страница {page} по {config.PAGE_SIZE}: {result}")
    print(f"Ожидание: страница {last_allowed_page} отвечает, {last_allowed_page + 1} — 404\n")


def main() -> None:
    config.RECON_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Папка результатов: {config.RECON_DIR}\n")
    step_1_robots()
    step_2_sitemap()
    step_3_rubricator()
    step_4_locations()
    step_5_api_limits()


if __name__ == "__main__":
    main()
