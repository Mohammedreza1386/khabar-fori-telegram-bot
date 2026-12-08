
import asyncio
import hashlib
import html
import logging
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urljoin

import aiohttp
import feedparser

# ==================================================
# KHABAR FORI TELEGRAM NEWS BOT
# ==================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL = os.getenv("DESTINATION_CHANNEL", "@Khabar_fori_2026").strip()
DATABASE = Path(os.getenv("DATABASE_PATH", "data/news.sqlite3"))

MAX_FEED_ENTRIES = 80
MAX_IMAGE_SIZE = 8 * 1024 * 1024
INITIAL_PUBLISH_LIMIT = 4
REQUEST_TIMEOUT = 35

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

# ==================================================
# NEWS SOURCES
# ==================================================

FEEDS = [
    {
        "name": "BBC فارسی",
        "url": "https://feeds.bbci.co.uk/persian/rss.xml",
    },
    {
        "name": "دویچه‌وله فارسی",
        "url": "https://rss.dw.com/xml/rss-fa-all",
    },
    {
        "name": "رادیو فردا",
        "url": "https://www.radiofarda.com/api/z-pqpiev-qpp",
    },
    {
        "name": "گوگل نیوز - ایران",
        "url": "https://news.google.com/rss/search?q=%D8%A7%DB%8C%D8%B1%D8%A7%D9%86&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز - جهان",
        "url": "https://news.google.com/rss/search?q=%D8%AC%D9%87%D8%A7%D9%86&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز - اقتصاد",
        "url": "https://news.google.com/rss/search?q=%D8%A7%D9%82%D8%AA%D8%B5%D8%A7%D8%AF&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز - ورزش",
        "url": "https://news.google.com/rss/search?q=%D9%88%D8%B1%D8%B2%D8%B4&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز - فناوری",
        "url": "https://news.google.com/rss/search?q=%D9%81%D9%86%D8%A7%D9%88%D8%B1%DB%8C&hl=fa&gl=IR&ceid=IR:fa",
    },
]

# ==================================================
# LOGGING
# ==================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("KhabarFori")

# ==================================================
# DATABASE
# ==================================================

DATABASE.parent.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(DATABASE)

db.execute("""
CREATE TABLE IF NOT EXISTS published (
    fingerprint TEXT PRIMARY KEY,
    title TEXT,
    source TEXT,
    published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS feed_initialized (
    feed_name TEXT PRIMARY KEY
)
""")

db.commit()


def is_published(key):
    return db.execute(
        "SELECT 1 FROM published WHERE fingerprint = ?",
        (key,),
    ).fetchone() is not None


def save_published(key, title, source):
    db.execute(
        """
        INSERT OR IGNORE INTO published
        (fingerprint, title, source)
        VALUES (?, ?, ?)
        """,
        (key, title, source),
    )
    db.commit()


def feed_is_initialized(name):
    return db.execute(
        "SELECT 1 FROM feed_initialized WHERE feed_name = ?",
        (name,),
    ).fetchone() is not None


def mark_feed_initialized(name):
    db.execute(
        "INSERT OR IGNORE INTO feed_initialized (feed_name) VALUES (?)",
        (name,),
    )
    db.commit()


# ==================================================
# TEXT CLEANUP
# ==================================================

def clean_text(value):
    value = html.unescape(str(value or ""))

    value = re.sub(
        r"<(script|style).*?>.*?</\1>",
        " ",
        value,
        flags=re.I | re.S,
    )

    value = re.sub(r"<[^>]+>", " ", value)

    value = re.sub(
        r"https?://\S+|www\.\S+|t\.me/\S+",
        "",
        value,
        flags=re.I,
    )

    value = re.sub(r"\s+", " ", value)
    return value.strip()


def has_persian_text(value):
    return bool(re.search(r"[آ-ی]", str(value or "")))


def make_fingerprint(title):
    normalized = clean_text(title).lower()
    normalized = re.sub(r"\s+", " ", normalized)

    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


# ==================================================
# ENTRY ORDER
# ==================================================

def entry_timestamp(entry):
    try:
        return entry.published_parsed
    except Exception:
        return None


def newest_first(entries):
    entries = list(entries)

    # RSS sources usually provide newest first.
    # Sort by publication date when available.
    try:
        entries.sort(
            key=lambda item: (
                entry_timestamp(item) is not None,
                entry_timestamp(item) or (1970, 1, 1, 0, 0, 0, 0, 0, 0),
            ),
            reverse=True,
        )
    except Exception:
        pass

    return entries


# ==================================================
# IMAGE DETECTION
# ==================================================

def get_image(entry, feed_url):

    for item in entry.get("media_content", []):
        image_url = item.get("url")
        if image_url:
            return urljoin(feed_url, image_url)

    for item in entry.get("media_thumbnail", []):
        image_url = item.get("url")
        if image_url:
            return urljoin(feed_url, image_url)

    for item in entry.get("enclosures", []):
        image_url = item.get("href") or item.get("url")
        content_type = item.get("type") or ""

        if image_url and content_type.startswith("image/"):
            return urljoin(feed_url, image_url)

    for item in entry.get("content", []):
        match = re.search(
            r'<img[^>]+src=["\']([^"\']+)',
            item.get("value", ""),
            re.I,
        )

        if match:
            return urljoin(feed_url, match.group(1))

    return None


# ==================================================
# TELEGRAM API
# ==================================================

async def telegram_request(session, method, data=None, image=None):

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    if image is not None:
        form = aiohttp.FormData()

        for key, value in (data or {}).items():
            form.add_field(key, str(value))

        form.add_field(
            "photo",
            image,
            filename="news.jpg",
            content_type="image/jpeg",
        )

        async with session.post(url, data=form) as response:
            result = await response.json(content_type=None)

    else:
        async with session.post(url, json=data or {}) as response:
            result = await response.json(content_type=None)

    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")

    return result


async def send_text(session, message):

    chunks = [
        message[i:i + 4000]
        for i in range(0, len(message), 4000)
    ]

    for chunk in chunks:
        await telegram_request(
            session,
            "sendMessage",
            {
                "chat_id": CHANNEL,
                "text": chunk,
                "link_preview_options": {
                    "is_disabled": True
                },
            },
        )


# ==================================================
# PUBLISH NEWS
# ==================================================

async def publish_news(session, title, summary, image_url):

    title = clean_text(title)
    summary = clean_text(summary)

    if not title or not has_persian_text(title):
        return False

    if not has_persian_text(summary):
        summary = ""

    # No source name or source link in the Telegram post.
    message = title

    if summary and summary.lower() != title.lower():
        message += "\n\n" + summary

    message += FOOTER

    image_bytes = None

    if image_url:
        try:
            timeout = aiohttp.ClientTimeout(total=25)

            async with session.get(
                image_url,
                timeout=timeout,
                allow_redirects=True,
            ) as response:

                if response.status == 200:
                    content_type = response.headers.get(
                        "Content-Type", ""
                    ).lower()

                    if content_type.startswith("image/"):
                        content = await response.content.read(
                            MAX_IMAGE_SIZE + 1
                        )

                        if len(content) <= MAX_IMAGE_SIZE:
                            image_bytes = content

        except Exception as error:
            log.warning("Image download failed: %s", error)

    if image_bytes:
        try:
            if len(message) <= 1024:
                await telegram_request(
                    session,
                    "sendPhoto",
                    {
                        "chat_id": CHANNEL,
                        "caption": message,
                    },
                    image=image_bytes,
                )
            else:
                await telegram_request(
                    session,
                    "sendPhoto",
                    {"chat_id": CHANNEL},
                    image=image_bytes,
                )
                await send_text(session, message)

            return True

        except Exception as error:
            log.warning(
                "Photo publishing failed; trying text: %s",
                error,
            )

    await send_text(session, message)
    return True


# ==================================================
# RSS READER
# ==================================================

async def read_feed(session, feed):

    name = feed["name"]
    feed_url = feed["url"]

    log.info("Checking feed: %s", name)

    try:
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)

        async with session.get(
            feed_url,
            timeout=timeout,
            allow_redirects=True,
        ) as response:

            log.info(
                "Feed HTTP status for %s: %s",
                name,
                response.status,
            )

            response.raise_for_status()
            raw_data = await response.read()

        parsed = feedparser.parse(raw_data)

        if not parsed.entries:
            log.warning("No entries found in feed: %s", name)
            return

        entries = newest_first(
            parsed.entries[:MAX_FEED_ENTRIES]
        )

        log.info(
            "Feed %s returned %s entries.",
            name,
            len(entries),
        )

        first_run = not feed_is_initialized(name)

        if first_run:
            entries_to_process = entries[:INITIAL_PUBLISH_LIMIT]

            for old_entry in entries[INITIAL_PUBLISH_LIMIT:]:
                old_title = clean_text(
                    old_entry.get("title", "")
                )

                if old_title:
                    save_published(
                        make_fingerprint(old_title),
                        old_title,
                        name,
                    )

            log.info(
                "First run for %s: checking latest %s entries.",
                name,
                len(entries_to_process),
            )
        else:
            entries_to_process = entries

        published_count = 0
        duplicate_count = 0
        rejected_count = 0

        for entry in entries_to_process:

            title = clean_text(entry.get("title", ""))

            if not title:
                continue

            key = make_fingerprint(title)

            if is_published(key):
                duplicate_count += 1
                continue

            if not has_persian_text(title):
                log.info(
                    "Skipped non-Persian title from %s: %s",
                    name,
                    title[:120],
                )

                save_published(key, title, name)
                rejected_count += 1
                continue

            summary = clean_text(entry.get("summary", ""))

            if not has_persian_text(summary):
                summary = ""

            image_url = get_image(entry, feed_url)

            success = await publish_news(
                session,
                title,
                summary,
                image_url,
            )

            if success:
                save_published(key, title, name)
                published_count += 1

                log.info(
                    "Published from %s: %s",
                    name,
                    title[:120],
                )

                await asyncio.sleep(2)

        if first_run:
            mark_feed_initialized(name)

        log.info(
            "Feed summary | %s | published=%s | duplicates=%s | rejected=%s",
            name,
            published_count,
            duplicate_count,
            rejected_count,
        )

    except Exception as error:
        log.exception("Feed error for %s: %s", name, error)


# ==================================================
# MAIN
# ==================================================

async def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing.")

    timeout = aiohttp.ClientTimeout(total=50)

    headers = {
        "User-Agent": "KhabarForiNewsBot/2.0",
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
    }

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=headers,
    ) as session:

        result = await telegram_request(
            session,
            "getMe",
        )

        username = result["result"]["username"]

        log.info(
            "Connected to Telegram bot: @%s",
            username,
        )

        await telegram_request(
            session,
            "getChat",
            {"chat_id": CHANNEL},
        )

        log.info(
            "Destination channel verified: %s",
            CHANNEL,
        )

        for feed in FEEDS:
            await read_feed(session, feed)

        log.info("All RSS checks completed.")


# ==================================================
# START
# ==================================================

if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        log.info("Bot stopped.")

    except Exception:
        log.exception("Fatal error")
        raise

    finally:
        db.close()
        
