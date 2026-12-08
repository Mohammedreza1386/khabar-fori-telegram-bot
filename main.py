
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

# ---------------- SETTINGS ----------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL = os.getenv(
    "DESTINATION_CHANNEL",
    "@Khabar_fori_2026"
).strip()

DATABASE = Path(
    os.getenv("DATABASE_PATH", "data/news.sqlite3")
)

CHECK_INTERVAL = int(
    os.getenv("CHECK_INTERVAL", "300")
)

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
        "name": "Google News فارسی",
        "url": "https://news.google.com/rss?hl=fa&gl=IR&ceid=IR:fa",
    },
]

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("khabar-fori")

# ---------------- DATABASE ----------------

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
db.commit()


def is_published(fingerprint):
    return db.execute(
        "SELECT 1 FROM published WHERE fingerprint=?",
        (fingerprint,),
    ).fetchone() is not None


def save_published(fingerprint, title, source):
    db.execute(
        """
        INSERT OR IGNORE INTO published
        (fingerprint, title, source)
        VALUES (?, ?, ?)
        """,
        (fingerprint, title, source),
    )
    db.commit()


# ---------------- CLEAN TEXT ----------------

def clean_text(value):
    value = html.unescape(value or "")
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


def fingerprint(title):
    normalized = clean_text(title).lower()
    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


def get_image(entry):
    for item in entry.get("media_content", []):
        url = item.get("url")
        if url:
            return url

    for item in entry.get("media_thumbnail", []):
        url = item.get("url")
        if url:
            return url

    for item in entry.get("enclosures", []):
        url = item.get("href") or item.get("url")
        if url and item.get("type", "").startswith("image/"):
            return url

    content = entry.get("content", [])
    for item in content:
        match = re.search(
            r'<img[^>]+src=["\']([^"\']+)',
            item.get("value", ""),
            re.I,
        )
        if match:
            return match.group(1)

    return None


# ---------------- TELEGRAM API ----------------

async def telegram_request(session, method, data=None, files=None):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    if files:
        form = aiohttp.FormData()

        for key, value in (data or {}).items():
            form.add_field(key, str(value))

        form.add_field(
            "photo",
            files,
            filename="news.jpg",
            content_type="image/jpeg",
        )

        async with session.post(url, data=form) as response:
            result = await response.json(content_type=None)
    else:
        async with session.post(
            url,
            json=data or {},
        ) as response:
            result = await response.json(content_type=None)

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {result}"
        )

    return result


async def publish_news(session, title, summary, image_url, source):
    text = clean_text(title)

    if summary:
        description = clean_text(summary)

        if description and description.lower() != text.lower():
            text += "\n\n" + description

    if not text:
        return False

    # انتساب منبع حفظ می‌شود؛ لینک خام منبع منتشر نمی‌شود.
    message = (
        text
        + "\n\nمنبع: "
        + source
        + FOOTER
    )

    if image_url:
        try:
            timeout = aiohttp.ClientTimeout(total=25)

            async with session.get(
                image_url,
                timeout=timeout,
                allow_redirects=True,
            ) as response:

                if response.status == 200:
                    image_bytes = await response.read()

                    if (
                        len(image_bytes) <= 8 * 1024 * 1024
                        and response.headers.get(
                            "Content-Type", ""
                        ).startswith("image/")
                    ):
                        caption = message[:1024]

                        await telegram_request(
                            session,
                            "sendPhoto",
                            {
                                "chat_id": CHANNEL,
                                "caption": caption,
                            },
                            image_bytes,
                        )

                        if len(message) > 1024:
                            await telegram_request(
                                session,
                                "sendMessage",
                                {
                                    "chat_id": CHANNEL,
                                    "text": message[1024:],
                                    "link_preview_options": {
                                        "is_disabled": True
                                    },
                                },
                            )

                        return True

        except Exception as error:
            log.warning("Image unavailable: %s", error)

    # اگر تصویر قابل دریافت نبود، متن منتشر می‌شود.
    for start in range(0, len(message), 4000):
        await telegram_request(
            session,
            "sendMessage",
            {
                "chat_id": CHANNEL,
                "text": message[start:start + 4000],
                "link_preview_options": {
                    "is_disabled": True
                },
            },
        )

    return True


# ---------------- RSS READER ----------------

async def read_feed(session, feed):
    log.info("Checking: %s", feed["name"])

    try:
        timeout = aiohttp.ClientTimeout(total=30)

        async with session.get(
            feed["url"],
            timeout=timeout,
            allow_redirects=True,
        ) as response:

            response.raise_for_status()
            raw_feed = await response.read()

        parsed = feedparser.parse(raw_feed)

        if parsed.bozo and not parsed.entries:
            log.warning(
                "Invalid RSS feed: %s",
                feed["name"],
            )
            return

        # از قدیمی به جدید منتشر می‌کنیم.
        for entry in reversed(parsed.entries[:30]):
            title = clean_text(entry.get("title", ""))

            if not title:
                continue

            key = fingerprint(title)

            if is_published(key):
                continue

            summary = entry.get("summary", "")
            image_url = get_image(entry)

            success = await publish_news(
                session,
                title,
                summary,
                image_url,
                feed["name"],
            )

            if success:
                save_published(
                    key,
                    title,
                    feed["name"],
                )

                log.info(
                    "Published: %s",
                    title[:100],
                )

                # جلوگیری از ارسال سریع و پشت‌سرهم
                await asyncio.sleep(2)

    except Exception:
        log.exception(
            "Feed failed: %s",
            feed["name"],
        )


# ---------------- MAIN ----------------

async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing."
        )

    timeout = aiohttp.ClientTimeout(total=40)

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers={
            "User-Agent": "KhabarForiNewsBot/1.0"
        },
    ) as session:

        # بررسی اولیه ربات و دسترسی کانال
        me = await telegram_request(
            session,
            "getMe",
        )

        log.info(
            "Bot connected: @%s",
            me["result"]["username"],
        )

        await telegram_request(
            session,
            "getChat",
            {"chat_id": CHANNEL},
        )

        log.info("Destination channel verified.")

        while True:
            for feed in FEEDS:
                await read_feed(session, feed)

            log.info(
                "Next RSS check in %s seconds.",
                CHECK_INTERVAL,
            )

            await asyncio.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Bot stopped.")
            
