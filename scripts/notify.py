"""ОТЧЁТ — уведомления в Telegram о новых объявлениях и снижении цены.

Какие объявления: найденные последним обходом crawl_listing рубрики (то есть по тому же фильтру, что скачивание).
    новые          — впервые замечены не раньше max_age_hours назад и о них ещё не сообщали;
    снижение цены  — цена упала не меньше чем на min_price_drop_pct % (история изменений raw_ad_changes).
Дубли уже известных объявлений пропускаются (skip_duplicates). Настройки — settings.json, раздел telegram.

Первый запуск: всё, что уже есть в выборке, отмечается как известное без отправки — дальше приходит только новое.
Объявление отмечается отправленным только после успешной отправки: если Telegram недоступен, уведомление уйдёт
при следующем запуске.

Сообщения проходят через серверы Telegram. Телефон автора в сообщение не добавляется, пока в settings.json
не включено telegram.include_phone.

Запуск из корня проекта (после build_clean):
    python -m scripts.notify --dry-run     # показать, что будет отправлено, ничего не отправляя
    python -m scripts.notify               # отправить
"""

import argparse
import html
import json
import re
import sqlite3
import time
from dataclasses import dataclass

from somontj import config, db, telegram
from somontj.web.common import activity_text, facts_line, format_price, load_attributes

SETTINGS = config.TELEGRAM


@dataclass
class Event:
    """Событие для уведомления: новое объявление или снижение цены."""

    kind: str  # new / price_drop
    key: str  # new: ad_id; price_drop: ad_id:changed_at
    ad: sqlite3.Row
    old_price: float | None = None
    new_price: float | None = None
    drop_pct: float | None = None


def last_run(connection: sqlite3.Connection, rubric_id: int) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM crawl_runs WHERE rubric_id = ? AND status = 'done' ORDER BY run_id DESC LIMIT 1",
        (rubric_id,),
    ).fetchone()
    assert row is not None, f"Нет успешных обходов рубрики {rubric_id}. Сначала: python -m scripts.crawl_listing"
    return row


def was_sent(connection: sqlite3.Connection, kind: str, key: str) -> bool:
    found = connection.execute("SELECT 1 FROM notifications_sent WHERE kind = ? AND key = ?", (kind, key)).fetchone()
    return found is not None


def mark_sent(connection: sqlite3.Connection, kind: str, key: str, ad_id: int | None) -> None:
    db.write_with_retry(
        connection,
        "INSERT OR IGNORE INTO notifications_sent (kind, key, ad_id, sent_at) VALUES (?, ?, ?, ?)",
        (kind, key, ad_id, db.now_utc()),
    )


def ads_of_run(connection: sqlite3.Connection, run_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT a.*, s.name AS seller_name, s.seller_kind, COALESCE(a.phone, s.phone) AS phone_any,
               r.listing_json
        FROM ads a
        JOIN crawl_run_ads c ON c.ad_id = a.ad_id AND c.run_id = ?
        JOIN raw_ads r ON r.ad_id = a.ad_id
        LEFT JOIN sellers s ON s.seller_id = a.seller_id
        WHERE a.removed_at IS NULL
        ORDER BY a.last_activity_at DESC
        """,
        (run_id,),
    ).fetchall()


def is_duplicate_of_known(connection: sqlite3.Connection, ad: sqlite3.Row) -> bool:
    """В группе дублей есть объявление, замеченное раньше этого."""
    if not ad["duplicate_group"]:
        return False
    earlier = connection.execute(
        "SELECT 1 FROM ads WHERE duplicate_group = ? AND ad_id != ? AND first_seen_at < ?",
        (ad["duplicate_group"], ad["ad_id"], ad["first_seen_at"]),
    ).fetchone()
    return earlier is not None


def _to_number(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def new_ad_event(connection: sqlite3.Connection, ad: sqlite3.Row, cutoff: str) -> Event | None:
    """Новое объявление, о котором ещё не сообщали. Дубль уже известного — отмечается без отправки."""
    is_recent = ad["first_seen_at"] >= cutoff
    if not is_recent or was_sent(connection, "new", str(ad["ad_id"])):
        return None
    if SETTINGS["skip_duplicates"] and is_duplicate_of_known(connection, ad):
        mark_sent(connection, "new", str(ad["ad_id"]), ad["ad_id"])
        return None
    return Event(kind="new", key=str(ad["ad_id"]), ad=ad)


def price_drop_events(connection: sqlite3.Connection, ad: sqlite3.Row, cutoff: str) -> list[Event]:
    """Снижения цены не меньше порога, о которых ещё не сообщали."""
    events = []
    changes = connection.execute(
        "SELECT * FROM raw_ad_changes WHERE ad_id = ? AND field = 'price' AND changed_at >= ? ORDER BY changed_at",
        (ad["ad_id"], cutoff),
    ).fetchall()
    for change in changes:
        old_price = _to_number(change["old_value"])
        new_price = _to_number(change["new_value"])
        if not old_price or new_price is None or new_price >= old_price:
            continue
        drop_pct = (old_price - new_price) / old_price * 100
        key = f"{ad['ad_id']}:{change['changed_at']}"
        if drop_pct >= float(SETTINGS["min_price_drop_pct"]) and not was_sent(connection, "price_drop", key):
            events.append(Event("price_drop", key, ad, old_price, new_price, drop_pct))
    return events


def find_events(connection: sqlite3.Connection, ads: list[sqlite3.Row]) -> list[Event]:
    """Новые объявления и снижения цены за последние max_age_hours, о которых ещё не сообщали."""
    cutoff = db.utc_hours_ago(float(SETTINGS["max_age_hours"]))
    events: list[Event] = []
    for ad in ads:
        if SETTINGS["send_new_ads"]:
            event = new_ad_event(connection, ad, cutoff)
            if event is not None:
                events.append(event)
        if SETTINGS["send_price_drops"]:
            events.extend(price_drop_events(connection, ad, cutoff))
    connection.commit()
    return events


def message_text(event: Event, attributes: dict[str, sqlite3.Row]) -> str:
    """Текст сообщения (HTML Telegram): событие, цена, комнаты, характеристики, район, автор, время, ссылка."""
    ad = event.ad
    if event.kind == "new":
        header = "🆕 <b>Новое объявление</b>"
    else:
        old_text = format_price(round(event.old_price or 0))
        new_text = format_price(round(event.new_price or 0))
        header = f"📉 <b>Цена снижена</b>: {old_text} → {new_text} (−{event.drop_pct or 0:.0f}%)"
    place_parts = [ad["district_admin"]]
    if ad["district"] and ad["district"] != ad["district_admin"]:
        place_parts.append(ad["district"])
    place = " · ".join(html.escape(part) for part in place_parts if part)
    lines = [
        header,
        f"<b>{format_price(ad['price'], ad['currency'])}</b> · {html.escape(ad['subrubric_name'] or '')}",
        facts_line(attributes),
        place,
        html.escape(ad["title"] or ""),
        f"автор: {html.escape(ad['seller_kind'] or 'не определено')}",
        f"{html.escape(activity_text(ad))} (Душанбе)",
    ]
    if SETTINGS["include_phone"] and ad["phone_any"]:
        lines.append(f"☎ {html.escape(ad['phone_any'])}")
    lines.append(f'<a href="{html.escape(ad["url"])}">Открыть на somon.tj</a>')
    return "\n".join(line for line in lines if line)


def photo_url(ad: sqlite3.Row) -> str | None:
    images = json.loads(ad["listing_json"]).get("images") or []
    return images[0].get("orig") if images else None


def send_events(connection: sqlite3.Connection, events: list[Event], limit: int) -> None:
    try:
        secrets = telegram.load_secrets()
    except telegram.TelegramError as error:
        raise SystemExit(f"ОШИБКА: {error}") from None
    if not secrets.get("chat_id"):
        raise SystemExit(
            "Нет id чата (TELEGRAM_CHAT_ID или secrets/telegram.json). Запустите: python -m scripts.telegram_setup",
        )
    token, chat_id = secrets["bot_token"], secrets["chat_id"]
    to_send = events[:limit]
    attributes = load_attributes(connection, [event.ad["ad_id"] for event in to_send])
    sent = 0
    stopped = False
    for event in to_send:
        text = message_text(event, attributes[event.ad["ad_id"]])
        image = photo_url(event.ad) if SETTINGS["send_photo"] else None
        try:
            if image:
                telegram.send_photo(token, chat_id, image, text)
            else:
                telegram.send_message(token, chat_id, text)
        except telegram.TelegramError as error:
            print(f"СТОП: {error}. Неотправленные уйдут при следующем запуске.")
            stopped = True
            break
        mark_sent(connection, event.kind, event.key, event.ad["ad_id"])
        connection.commit()
        sent += 1
        time.sleep(float(SETTINGS["pause_between_messages_sec"]))

    rest = len(events) - sent
    if not stopped and rest > 0:
        telegram.send_message(token, chat_id, f"…и ещё {rest}: уйдут при следующем запуске, или смотрите мини-сайт.")
    print(f"Отправлено: {sent}; осталось: {rest}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Уведомления в Telegram")
    parser.add_argument("--rubric", type=int, default=config.DEFAULT_RUBRIC_ID)
    parser.add_argument("--dry-run", action="store_true", help="показать, что будет отправлено, не отправляя")
    parser.add_argument("--limit", type=int, default=int(SETTINGS["max_messages_per_run"]))
    args = parser.parse_args()

    if not SETTINGS["enabled"]:
        print("Уведомления выключены (settings.json: telegram.enabled = false)")
        return
    connection = db.connect()
    run = last_run(connection, args.rubric)
    ads = ads_of_run(connection, run["run_id"])
    print(f"Обход №{run['run_id']} ({run['started_at']} UTC), объявлений на сайте в выборке: {len(ads)}")

    events = find_events(connection, ads)
    new_count = sum(1 for event in events if event.kind == "new")
    print(f"К отправке: новых {new_count}, снижений цены {len(events) - new_count}")

    is_first_run = connection.execute("SELECT 1 FROM notifications_sent WHERE kind = 'baseline'").fetchone() is None
    if args.dry_run:
        if is_first_run:
            print("Это первый запуск: при отправке всё это будет отмечено как известное, без сообщений.")
        attributes = load_attributes(connection, [event.ad["ad_id"] for event in events[:3]])
        print("Пробный режим, первые сообщения:\n")
        for event in events[:3]:
            print(re.sub(r"<[^>]+>", "", message_text(event, attributes[event.ad["ad_id"]])), "\n---")
        return

    if is_first_run:
        for event in events:
            mark_sent(connection, event.kind, event.key, event.ad["ad_id"])
        mark_sent(connection, "baseline", db.now_utc(), None)
        connection.commit()
        print(f"Первый запуск: {len(events)} событий отмечены как известные без отправки. Дальше — только новое.")
        return

    send_events(connection, events, args.limit)


if __name__ == "__main__":
    main()
