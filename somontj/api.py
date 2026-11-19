"""Обращения к API somon.tj. Все адреса проверены при разведке, см. docs/site_structure.md."""

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

from somontj import client, config

# Фильтры списка объявлений, например {"rubric": 217, "price_min": 0, "price_max": 1000}
Filters = dict[str, str | int]


# ---------- Справочники ----------


def get_rubricator() -> list[dict[str, Any]]:
    """Дерево рубрик: id, name, path, adv_count, children."""
    return client.fetch_json(config.API_URL + "/v2/spa/rubrics/rubricator/index/")


def get_locations() -> list[dict[str, Any]]:
    """Города: id, name, slug, coordinates."""
    return client.fetch_json(config.API_URL + "/locations/")


def get_filters(rubric_path: str) -> dict[str, Any]:
    """Фильтры рубрики с расшифровкой кодов (choices). rubric_path вида 'nedvizhimost/arenda-kvartir'."""
    return client.fetch_json(f"{config.API_URL}/v2/spa/adverts/filters/{rubric_path}/")


def get_rubric_page(rubric_id: int) -> dict[str, Any]:
    """Страница рубрики: rubric (название, slug, предки), child_rubrics (подрубрики с id, path, count), count."""
    return client.fetch_json(f"{config.API_URL}/v2/spa/adverts/listing/?rubric={rubric_id}")


def get_site_listing(path: str, query: str) -> dict[str, Any]:
    """Страница списка так, как её видит сайт по ссылке. Отдаёт rubric, count, title.

    path — путь без домена ('nedvizhimost/arenda-kvartir/...'), query — строка после '?'.
    """
    return client.fetch_json(f"{config.API_URL}/v2/spa/adverts/listing/{path.strip('/')}/?{query}")


def rubric_path(rubric: dict[str, Any]) -> str:
    """Путь рубрики вида 'nedvizhimost/arenda-kvartir' из её slug и предков (поле rubric страницы рубрики)."""
    slugs = [ancestor["slug"] for ancestor in rubric.get("ancestors") or []]
    slugs.append(rubric["slug"])
    return "/".join(slugs)


def list_leaf_rubrics(rubricator: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Все конечные рубрики (без детей) одним списком."""
    leaves: list[dict[str, Any]] = []
    for node in rubricator:
        children = node.get("children") or []
        if children:
            leaves.extend(list_leaf_rubrics(children))
        else:
            leaves.append(node)
    return leaves


def find_rubric(rubricator: list[dict[str, Any]], rubric_id: int) -> dict[str, Any]:
    """Ищет рубрику по id на любом уровне дерева."""
    for node in rubricator:
        if node["id"] == rubric_id:
            return node
        children = node.get("children") or []
        if children:
            try:
                return find_rubric(children, rubric_id)
            except KeyError:
                pass
    raise KeyError(f"Рубрика {rubric_id} не найдена")


# ---------- Объявления ----------


def items_url(page: int, page_size: int, filters: Filters) -> str:
    """Адрес страницы списка объявлений."""
    params: Filters = {"page": page, "page_size": page_size}
    params.update(filters)
    return f"{config.API_URL}/items/?{urlencode(params)}"


def get_items_page(page: int, filters: Filters, page_size: int = config.PAGE_SIZE) -> dict[str, Any]:
    """Одна страница списка: count, next, results."""
    return client.fetch_json(items_url(page, page_size, filters))


def count_items(filters: Filters) -> int:
    """Сколько объявлений подходит под фильтры (запрашивает 1 объявление)."""
    first_page = get_items_page(1, filters, page_size=1)
    return int(first_page["count"])


def iter_items_pages(filters: Filters) -> Iterator[tuple[int, dict[str, Any]]]:
    """Идёт по страницам списка, пока есть следующая. Отдаёт (номер страницы, ответ)."""
    page = 1
    while True:
        data = get_items_page(page, filters)
        yield page, data
        if not data.get("next"):
            return
        page += 1


def get_item_card(item_id: int) -> dict[str, Any]:
    """Подробная карточка объявления (полей больше, чем в списке)."""
    return client.fetch_json(f"{config.API_URL}/items/{item_id}/")


def get_seller_profile(seller_id: int) -> dict[str, Any]:
    """Публичный профиль продавца: адрес, сайт, часы работы, «о себе», рейтинг."""
    return client.fetch_json(f"{config.API_URL}/v2/spa/users/{seller_id}/")


def get_phone(ad_id: int, cookie: str) -> dict[str, Any]:
    """Телефон объявления: phone, permissions. Нужна сессия аккаунта. Показ телефона сайт учитывает."""
    return client.fetch_json(f"{config.API_URL}/items/get_phone/{ad_id}/", cookie=cookie)


def get_seller_reviews(seller_id: int, page_url: str | None = None) -> dict[str, Any]:
    """Отзывы о продавце: seller, header (средняя оценка, число отзывов), reviews (results, next_page).

    Вход не нужен. page_url — адрес следующей страницы, если сайт его отдал.
    """
    url = page_url or f"{config.API_URL}/v2/spa/users/{seller_id}/reviews/"
    return client.fetch_json(url)


def advert_page_url(item: dict[str, Any]) -> str:
    """Адрес HTML-страницы объявления."""
    return f"{config.SITE_URL}/adv/{item['id']}_{item['slug']}/"
