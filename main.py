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

CHANNEL = os.getenv(
    "DESTINATION_CHANNEL",
    "@Khabar_fori_2026"
).strip()

DATABASE = Path(
    os.getenv("DATABASE_PATH", "data/news.sqlite3")
)

MAX_FEED_ENTRIES = 50
MAX_IMAGE_SIZE = 8 * 1024 * 1024
INITIAL_PUBLISH_LIMIT = 3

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
        "url": "https://rss.dw.com/rdf/rss-per-all",
    },
    {
        "name": "Google News فارسی",
        "url": "https://news.google.com/rss?hl=fa&gl=IR&ceid=IR:fa",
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

db.execute("""
CREATE TABLE IF NOT EXISTS feed_backfill (
    feed_name TEXT PRIMARY KEY,
    started INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0
)
""")

db.commit()


def is_published(key):
    result = db.execute(
        "SELECT 1 FROM published WHERE fingerprint = ?",
        (key,),
    ).fetchone()

    return result is not None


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


def mark_feed_initialized(name):
    db.execute(
        """
        INSERT OR IGNORE INTO feed_initialized (feed_name)
        VALUES (?)
        """,
        (name,),
    )

    db.commit()


def feed_is_initialized(name):
    return db.execute(
        "SELECT 1 FROM feed_initialized WHERE feed_name = ?",
        (name,),
    ).fetchone() is not None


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
    return bool(
        re.search(r"[آ-ی]", str(value or ""))
    )


def make_fingerprint(title):
    normalized = clean_text(title).lower()

    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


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

async def telegram_request(
    session,
    method,
    data=None,
    image=None,
):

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

        async with session.post(
            url,
            data=form,
        ) as response:

            result = await response.json(
                content_type=None
            )

    else:

        async with session.post(
            url,
            json=data or {},
        ) as response:

            result = await response.json(
                content_type=None
            )

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )

    return result


async def send_text(session, text):

    chunks = [
        text[i:i + 4000]
        for i in range(0, len(text), 4000)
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

async def publish_news(
    session,
    title,
    summary,
    image_url,
    source,
):

    title = clean_text(title)
    summary = clean_text(summary)

    if not title:
        return False

    # Never publish a non-Persian title
    if not has_persian_text(title):
        log.info(
            "Rejected non-Persian title: %s",
            title[:120],
        )
        return False

    # Remove summaries without Persian text
    if not has_persian_text(summary):
        summary = ""

    message = title

    if summary and summary.lower() != title.lower():
        message += "\n\n" + summary

    message += "\n\nمنبع: " + source
    message += FOOTER

    image_bytes = None

    # Download image if available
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
                        "Content-Type",
                        "",
                    ).lower()

                    content_length = response.headers.get(
                        "Content-Length"
                    )

                    if (
                        content_length
                        and int(content_length) > MAX_IMAGE_SIZE
                    ):
                        raise ValueError("Image too large")

                    if content_type.startswith("image/"):

                        content = await response.content.read(
                            MAX_IMAGE_SIZE + 1
                        )

                        if len(content) <= MAX_IMAGE_SIZE:
                            image_bytes = content

        except Exception as error:

            log.warning(
                "Image download failed: %s",
                error,
            )

    # Publish photo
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
                    {
                        "chat_id": CHANNEL,
                    },
                    image=image_bytes,
                )

                await send_text(session, message)

            return True

        except Exception as error:

            log.warning(
                "Photo publishing failed: %s",
                error,
            )

    # Text-only fallback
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

        timeout = aiohttp.ClientTimeout(total=35)

        async with session.get(
            feed_url,
            timeout=timeout,
            allow_redirects=True,
        ) as response:

            response.raise_for_status()
            raw_data = await response.read()

        parsed = feedparser.parse(raw_data)

        if parsed.bozo and not parsed.entries:

            log.warning(
                "Invalid feed: %s",
                name,
            )

            return

        if not parsed.entries:

            log.warning(
                "No entries found in feed: %s",
                name,
            )

            return

        entries = list(
            reversed(
                parsed.entries[:MAX_FEED_ENTRIES]
            )
        )

        first_run = not feed_is_initialized(name)

        backfill_state = db.execute(
            """
            SELECT started, done
            FROM feed_backfill
            WHERE feed_name = ?
            """,
            (name,),
        ).fetchone()

        # ------------------------------------------
        # FIRST RUN: publish latest 3 news
        # ------------------------------------------

        if first_run:

            entries_to_process = entries[-INITIAL_PUBLISH_LIMIT:]
            older_entries = entries[:-INITIAL_PUBLISH_LIMIT]

            for entry in older_entries:

                old_title = clean_text(
                    entry.get("title", "")
                )

                if not old_title:
                    continue

                save_published(
                    make_fingerprint(old_title),
                    old_title,
                    name,
                )

            log.info(
                "First run for %s: latest %s items will be published.",
                name,
                len(entries_to_process),
            )

        # ------------------------------------------
        # OLD DATABASE: one-time backfill
        # ------------------------------------------

        elif backfill_state is None:

            entries_to_process = entries[-INITIAL_PUBLISH_LIMIT:]

            for entry in entries_to_process:

                old_title = clean_text(
                    entry.get("title", "")
                )

                if not old_title:
                    continue

                db.execute(
                    """
                    DELETE FROM published
                    WHERE fingerprint = ? AND source = ?
                    """,
                    (
                        make_fingerprint(old_title),
                        name,
                    ),
                )

            db.execute(
                """
                INSERT INTO feed_backfill
                (feed_name, started, done)
                VALUES (?, 1, 0)
                """,
                (name,),
            )

            db.commit()

            log.info(
                "One-time backfill started for %s: latest %s items.",
                name,
                len(entries_to_process),
            )

        # ------------------------------------------
        # NORMAL RUN OR BACKFILL RETRY
        # ------------------------------------------

        else:

            entries_to_process = entries

        # ------------------------------------------
        # PUBLISH UNSEEN NEWS
        # ------------------------------------------

        for entry in entries_to_process:

            title = clean_text(
                entry.get("title", "")
            )

            if not title:
                continue

            key = make_fingerprint(title)

            if is_published(key):
                continue

            # Skip English or other non-Persian titles
            if not has_persian_text(title):

                log.info(
                    "Skipped non-Persian news from %s: %s",
                    name,
                    title[:120],
                )

                save_published(
                    key,
                    title,
                    name,
                )

                continue

            summary = clean_text(
                entry.get("summary", "")
            )

            # Remove English-only summaries
            if not has_persian_text(summary):
                summary = ""

            image_url = get_image(
                entry,
                feed_url,
            )

            success = await publish_news(
                session,
                title,
                summary,
                image_url,
                name,
            )

            if success:

                save_published(
                    key,
                    title,
                    name,
                )

                log.info(
                    "Published from %s: %s",
                    name,
                    title[:120],
                )

                await asyncio.sleep(2)

        # ------------------------------------------
        # MARK INITIALIZATION / BACKFILL COMPLETE
        # ------------------------------------------

        if first_run:

            mark_feed_initialized(name)

            db.execute(
                """
                INSERT OR REPLACE INTO feed_backfill
                (feed_name, started, done)
                VALUES (?, 1, 1)
                """,
                (name,),
            )

            db.commit()

        elif backfill_state is None or (
            backfill_state and not backfill_state[1]
        ):

            db.execute(
                """
                UPDATE feed_backfill
                SET done = 1
                WHERE feed_name = ?
                """,
                (name,),
            )

            db.commit()

            log.info(
                "One-time backfill completed for %s.",
                name,
            )

    except Exception:

        log.exception(
            "Feed error: %s",
            name,
        )


# ==================================================
# MAIN
# ==================================================

async def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing."
        )

    timeout = aiohttp.ClientTimeout(total=45)

    headers = {
        "User-Agent": "KhabarForiNewsBot/1.0"
    }

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers=headers,
    ) as session:

        # Verify bot
        result = await telegram_request(
            session,
            "getMe",
        )

        username = result["result"]["username"]

        log.info(
            "Connected to Telegram bot: @%s",
            username,
        )

        # Verify destination channel
        await telegram_request(
            session,
            "getChat",
            {
                "chat_id": CHANNEL
            },
        )

        log.info(
            "Destination channel verified: %s",
            CHANNEL,
        )

        # Check all RSS sources
        for feed in FEEDS:

            await read_feed(
                session,
                feed,
            )

        log.info(
            "All RSS checks completed."
        )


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
