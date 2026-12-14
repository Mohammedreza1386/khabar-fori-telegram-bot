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

MAX_FEED_ENTRIES = 80
MAX_IMAGE_SIZE = 8 * 1024 * 1024
MAX_VIDEO_SIZE = 49 * 1024 * 1024
INITIAL_PUBLISH_LIMIT = 4
MAX_NEW_ATTEMPTS_PER_FEED = 2
TRANSLATION_RETRIES = 2

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

# ==================================================
# NEWS SOURCES
# ==================================================

FEEDS = [
    {"name": "BBC فارسی", "url": "https://feeds.bbci.co.uk/persian/rss.xml"},
    {"name": "دویچه‌وله فارسی", "url": "https://rss.dw.com/xml/rss-fa-all"},
    {"name": "ایسنا", "url": "https://www.isna.ir/rss"},
    {"name": "خبرگزاری مهر", "url": "https://www.mehrnews.com/rss"},
    {"name": "خبرگزاری تسنیم", "url": "https://www.tasnimnews.com/fa/rss/feed/0/8/0/%D9%85%D9%87%D9%85%D8%AA%D8%B1%DB%8C%D9%86-%D8%A7%D8%AE%D8%A8%D8%A7%D8%B1-%D8%AA%D8%B3%D9%86%DB%8C%D9%85"},
    {"name": "باشگاه خبرنگاران جوان", "url": "https://www.yjc.ir/fa/rss/allnews"},
    {"name": "تابناک", "url": "https://www.tabnak.ir/fa/rss/allnews"},
    {"name": "خبرآنلاین", "url": "https://www.khabaronline.ir/rss"},
    {"name": "عصر ایران", "url": "https://www.asriran.com/fa/rss/allnews"},
    {"name": "گوگل نیوز ایران", "url": "https://news.google.com/rss/search?q=%D8%A7%DB%8C%D8%B1%D8%A7%D9%86+OR+%D8%AA%D9%87%D8%B1%D8%A7%D9%86+OR+%D8%A7%D8%B3%D8%AA%D8%A7%D9%86%D9%87%D8%A7&hl=fa&gl=IR&ceid=IR:fa"},
    {"name": "گوگل نیوز جهان", "url": "https://news.google.com/rss/search?q=%D8%A7%D8%AE%D8%A8%D8%A7%D8%B1+%D8%AC%D9%87%D8%A7%D9%86+OR+%D8%A8%DB%8C%D9%86%E2%80%8C%D8%A7%D9%84%D9%85%D9%84%D9%84&hl=fa&gl=IR&ceid=IR:fa"},
    {"name": "گوگل نیوز اقتصاد", "url": "https://news.google.com/rss/search?q=%D8%A7%D9%82%D8%AA%D8%B5%D8%A7%D8%AF+OR+%D8%A8%D8%A7%D8%B2%D8%A7%D8%B1+OR+%D8%A7%D8%B1%D8%B2+OR+%D8%A8%D9%88%D8%B1%D8%B3&hl=fa&gl=IR&ceid=IR:fa"},
    {"name": "گوگل نیوز ورزش", "url": "https://news.google.com/rss/search?q=%D9%88%D8%B1%D8%B2%D8%B4+OR+%D9%81%D9%88%D8%AA%D8%A8%D8%A7%D9%84+OR+%D8%B1%D9%88%D9%86%D8%A7%D9%84%D8%AF%D9%88&hl=fa&gl=IR&ceid=IR:fa"},
    {"name": "گوگل نیوز فناوری", "url": "https://news.google.com/rss/search?q=%D9%81%D9%86%D8%A7%D9%88%D8%B1%DB%8C+OR+%D8%AA%DA%A9%D9%86%D9%88%D9%84%D9%88%DA%98%DB%8C+OR+%D9%87%D9%88%D8%B4+%D9%85%D8%B5%D9%86%D9%88%D8%B9%DB%8C&hl=fa&gl=IR&ceid=IR:fa"},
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
CREATE TABLE IF NOT EXISTS translation_cache (
    source_hash TEXT PRIMARY KEY,
    translated_text TEXT NOT NULL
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

SOURCE_NAMES = [
    "BBC Persian",
    "BBC News",
    "BBC فارسی",
    "بی‌بی‌سی فارسی",
    "بی بی سی فارسی",
    "دویچه وله",
    "Deutsche Welle",
    "DW News",
    "DW فارسی",
    "Reuters",
    "رویترز",
    "CNN",
    "الجزیره",
    "Radio Farda",
    "رادیو فردا",
    "Associated Press",
    "AP News",
    "The Guardian",
    "New York Times",
    "Google News",
    "گوگل نیوز",
    "خبرگزاری مهر",
    "خبرگزاری تسنیم",
    "تسنیم",
    "باشگاه خبرنگاران جوان",
    "خبرگزاری ایسنا",
    "ایسنا",
    "خبرآنلاین",
    "تابناک",
    "عصر ایران",
    "YJC",
]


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


def remove_source_names(text, feed_name=""):
    text = clean_text(text)

    names = SOURCE_NAMES.copy()

    if feed_name:
        names.append(feed_name)

    for name in names:
        if not name:
            continue

        text = re.sub(
            re.escape(name),
            "",
            text,
            flags=re.IGNORECASE,
        )

    text = re.sub(
        r"(منبع خبر|منبع|Source|Via)\s*[:：]\s*[^.!؟\n،]*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(
        r"https?://\S+|www\.\S+",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(r"\s+", " ", text)

    return text.strip(" -|،؛:.")


def has_persian_text(text):
    return bool(re.search(r"[آ-ی]", str(text or "")))


def make_fingerprint(title):
    normalized = clean_text(title).lower()
    normalized = re.sub(r"\s+", " ", normalized)

    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


# ==================================================
# AUTOMATIC PERSIAN TRANSLATION
# ==================================================

async def translate_to_persian(session, text, feed_name=""):
    text = remove_source_names(text, feed_name)

    if not text:
        return ""

    persian_count = len(
        re.findall(r"[آ-ی]", text)
    )

    latin_count = len(
        re.findall(r"[A-Za-z]", text)
    )

    needs_translation = (
        persian_count == 0
        or latin_count >= max(5, persian_count * 0.20)
    )

    if not needs_translation:
        return text

    source_hash = hashlib.sha256(
        text[:4500].encode("utf-8")
    ).hexdigest()

    cached = db.execute(
        """
        SELECT translated_text
        FROM translation_cache
        WHERE source_hash = ?
        """,
        (source_hash,),
    ).fetchone()

    if cached:
        return cached[0]

    url = "https://translate.googleapis.com/translate_a/single"

    params = {
        "client": "gtx",
        "sl": "auto",
        "tl": "fa",
        "dt": "t",
        "q": text[:4500],
    }

    for attempt in range(TRANSLATION_RETRIES + 1):
        try:
            timeout = aiohttp.ClientTimeout(total=20)

            async with session.get(
                url,
                params=params,
                timeout=timeout,
            ) as response:

                if response.status == 429 or response.status >= 500:

                    retry_after = response.headers.get(
                        "Retry-After",
                        "",
                    )

                    try:
                        delay = min(
                            12,
                            max(2, int(retry_after)),
                        )
                    except (TypeError, ValueError):
                        delay = 2 ** (attempt + 1)

                    if attempt < TRANSLATION_RETRIES:
                        log.warning(
                            "Translation rate limited (HTTP %s); retrying in %ss.",
                            response.status,
                            delay,
                        )

                        await asyncio.sleep(delay)
                        continue

                    log.warning(
                        "Translation unavailable after retries (HTTP %s).",
                        response.status,
                    )

                    return ""

                response.raise_for_status()

                data = await response.json(
                    content_type=None
                )

            translated = "".join(
                part[0]
                for part in data[0]
                if part and part[0]
            )

            translated = remove_source_names(
                translated,
                feed_name,
            )

            if not translated or not has_persian_text(translated):
                log.warning(
                    "Translation did not produce Persian text."
                )
                return ""

            translated_persian = len(
                re.findall(r"[آ-ی]", translated)
            )

            translated_latin = len(
                re.findall(r"[A-Za-z]", translated)
            )

            if translated_latin > translated_persian:
                log.warning(
                    "Translation rejected because too much English remains."
                )
                return ""

            db.execute(
                """
                INSERT OR REPLACE INTO translation_cache
                (source_hash, translated_text)
                VALUES (?, ?)
                """,
                (source_hash, translated),
            )

            db.commit()

            return translated

        except (
            aiohttp.ClientError,
            asyncio.TimeoutError,
            ValueError,
        ) as error:

            if attempt < TRANSLATION_RETRIES:
                delay = 2 ** (attempt + 1)

                log.warning(
                    "Translation request failed; retrying in %ss: %s",
                    delay,
                    error,
                )

                await asyncio.sleep(delay)

            else:
                log.warning(
                    "Translation service unavailable after retries: %s",
                    error,
                )

        except Exception:
            log.exception(
                "Unexpected translation error."
            )
            break

    return ""


# ==================================================
# ENTRY ORDER
# ==================================================

def newest_first(entries):
    entries = list(entries)

    try:
        entries.sort(
            key=lambda entry: (
                entry.get("published_parsed") is not None,
                tuple(entry.get("published_parsed") or ()),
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
# VIDEO DETECTION
# ==================================================

def get_video(entry, feed_url):
    """Find a direct MP4/M4V/MOV URL advertised by an RSS entry."""

    candidates = []

    def add_candidate(url):
        if url:
            candidates.append(str(url).strip())

    for item in entry.get("media_content", []):
        media_url = item.get("url")
        media_type = (item.get("type") or "").lower()
        medium = (item.get("medium") or "").lower()

        if media_url and (
            media_type.startswith("video/")
            or medium == "video"
            or re.search(
                r"\.(mp4|m4v|mov)(?:$|[?#])",
                media_url,
                re.I,
            )
        ):
            add_candidate(media_url)

    for item in entry.get("enclosures", []):
        media_url = item.get("href") or item.get("url")
        media_type = (item.get("type") or "").lower()

        if media_url and (
            media_type.startswith("video/")
            or re.search(
                r"\.(mp4|m4v|mov)(?:$|[?#])",
                media_url,
                re.I,
            )
        ):
            add_candidate(media_url)

    for item in entry.get("links", []):
        media_url = item.get("href")
        media_type = (item.get("type") or "").lower()
        rel = (item.get("rel") or "").lower()

        if media_url and (
            media_type.startswith("video/")
            or (
                rel == "enclosure"
                and re.search(
                    r"\.(mp4|m4v|mov)(?:$|[?#])",
                    media_url,
                    re.I,
                )
            )
        ):
            add_candidate(media_url)

    html_values = [
        item.get("value", "")
        for item in entry.get("content", [])
    ]

    html_values.append(
        entry.get("summary_detail", {}).get("value", "")
    )

    html_values.append(
        entry.get("description", "")
    )

    for value in html_values:
        if not value:
            continue

        matches = re.findall(
            r'<(?:video|source)[^>]+src=["\']([^"\']+)["\']',
            value,
            re.I,
        )

        candidates.extend(matches)

    for candidate in candidates:
        video_url = urljoin(feed_url, candidate)

        path = (
            video_url
            .split("?", 1)[0]
            .split("#", 1)[0]
            .lower()
        )

        if path.endswith((".mp4", ".m4v", ".mov")):
            log.info("Direct video found in RSS entry.")
            return video_url

    return None


# ==================================================
# TELEGRAM API
# ==================================================

async def telegram_request(
    session,
    method,
    data=None,
    image=None,
    video=None,
):

    url = (
        f"https://api.telegram.org/bot"
        f"{BOT_TOKEN}/{method}"
    )

    if image is not None or video is not None:

        form = aiohttp.FormData()

        for key, value in (data or {}).items():
            form.add_field(key, str(value))

        if video is not None:
            form.add_field(
                "video",
                video,
                filename="news.mp4",
                content_type="video/mp4",
            )
        else:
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

async def publish_news(
    session,
    title,
    summary,
    image_url,
    video_url,
    feed_name,
):

    title = await translate_to_persian(
        session,
        title,
        feed_name,
    )

    if not title or not has_persian_text(title):
        log.warning(
            "News rejected: title could not be translated."
        )
        return False

    summary = await translate_to_persian(
        session,
        summary,
        feed_name,
    )

    title = remove_source_names(title, feed_name)
    summary = remove_source_names(summary, feed_name)

    if not title:
        return False

    message = title

    if summary and summary.lower() != title.lower():
        message += "\n\n" + summary

    message = remove_source_names(
        message,
        feed_name,
    )

    if not has_persian_text(message):
        return False

    message += FOOTER

    # ==================================================
    # DOWNLOAD VIDEO
    # ==================================================

    video_bytes = None

    if video_url:

        try:
            timeout = aiohttp.ClientTimeout(total=35)

            async with session.get(
                video_url,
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

                    video_path = (
                        video_url
                        .split("?", 1)[0]
                        .split("#", 1)[0]
                        .lower()
                    )

                    looks_like_video = (
                        content_type.startswith("video/")
                        or (
                            content_type in (
                                "application/octet-stream",
                                "binary/octet-stream",
                            )
                            and video_path.endswith(
                                (".mp4", ".m4v", ".mov")
                            )
                        )
                    )

                    if looks_like_video:

                        try:
                            too_large = (
                                bool(content_length)
                                and int(content_length) > MAX_VIDEO_SIZE
                            )
                        except (TypeError, ValueError):
                            too_large = False

                        if too_large:

                            log.warning(
                                "Video is larger than upload limit."
                            )

                        else:

                            content = await response.content.read(
                                MAX_VIDEO_SIZE + 1
                            )

                            if len(content) <= MAX_VIDEO_SIZE:
                                video_bytes = content

                            else:
                                log.warning(
                                    "Video exceeded upload limit."
                                )

                    else:
                        log.warning(
                            "Video URL returned unexpected content type: %s",
                            content_type,
                        )

                else:
                    log.warning(
                        "Video download HTTP status: %s",
                        response.status,
                    )

        except Exception as error:

            log.warning(
                "Video download failed: %s",
                error,
            )

    # ==================================================
    # SEND VIDEO TO TELEGRAM
    # ==================================================

    if video_bytes:

        try:

            if len(message) <= 1024:

                await telegram_request(
                    session,
                    "sendVideo",
                    {
                        "chat_id": CHANNEL,
                        "caption": message,
                        "supports_streaming": "true",
                    },
                    video=video_bytes,
                )

            else:

                await telegram_request(
                    session,
                    "sendVideo",
                    {
                        "chat_id": CHANNEL,
                        "supports_streaming": "true",
                    },
                    video=video_bytes,
                )

                await send_text(
                    session,
                    message,
                )

            log.info(
                "Video published successfully."
            )

            return True

        except Exception as error:

            log.warning(
                "Video publishing failed: %s",
                error,
            )

    # ==================================================
    # DOWNLOAD IMAGE
    # ==================================================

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
                        "Content-Type",
                        "",
                    ).lower()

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

    # ==================================================
    # SEND IMAGE TO TELEGRAM
    # ==================================================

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

                await send_text(
                    session,
                    message,
                )

            return True

        except Exception as error:

            log.warning(
                "Photo publishing failed: %s",
                error,
            )

    # ==================================================
    # TEXT FALLBACK
    # ==================================================

    await send_text(
        session,
        message,
    )

    return True


# ==================================================
# GOOGLE NEWS RELEVANCE FILTER
# ==================================================

GOOGLE_FILTERS = {
    "گوگل نیوز ایران": re.compile(
        r"ایران|تهران|ایرانی|استان|مجلس|دولت|وزارت|رئیس.?جمهور|سپاه|ارتش|تحریم|برجام|نفت|خلیج فارس|کرج|اصفهان|شیراز|تبریز|مشهد",
        re.I,
    ),

    "گوگل نیوز اقتصاد": re.compile(
        r"اقتصاد|بازار|ارز|دلار|یورو|طلا|سکه|بورس|بانک|تورم|نفت|تجارت|صادرات|واردات|قیمت|سهام|سرمایه|financial|economy|market",
        re.I,
    ),

    "گوگل نیوز ورزش": re.compile(
        r"ورزش|فوتبال|والیبال|بسکتبال|تنیس|کشتی|المپیک|لیگ|النصر|رونالدو|مسی|نیمار|رئال|بارسلونا|منچستر|پرسپولیس|استقلال|champions|football|soccer|basketball|tennis|nba|ronaldo|messi",
        re.I,
    ),

    "گوگل نیوز فناوری": re.compile(
        r"فناوری|تکنولوژی|هوش مصنوعی|اینترنت|موبایل|گوشی|اپلیکیشن|نرم.?افزار|سخت.?افزار|ربات|فضا|ماهواره|امنیت سایبری|technology|artificial intelligence|software|smartphone|cyber",
        re.I,
    ),

    "گوگل نیوز جهان": re.compile(
        r"جهان|بین.?الملل|آمریکا|روسیه|چین|اروپا|اسرائیل|فلسطین|اوکراین|سازمان ملل|خاورمیانه|جهانی|world|international|global",
        re.I,
    ),
}


def is_relevant_entry(title, feed):
    pattern = GOOGLE_FILTERS.get(feed.get("name", ""))

    if pattern is None:
        return True

    # نام رسانه‌ای که گوگل به انتهای عنوان اضافه می‌کند
    # از بررسی موضوع خبر کنار گذاشته می‌شود.
    main_title = re.split(
        r"\s[-–—|]\s",
        title,
        maxsplit=1,
    )[0]

    if pattern.search(main_title):
        return True

    log.info(
        "Google News item filtered as unrelated | %s | %s",
        feed.get("name", ""),
        title[:100],
    )

    return False


# ==================================================
# RSS READER
# ==================================================

async def read_feed(session, feed):

    name = feed["name"]
    feed_url = feed["url"]

    log.info(
        "Checking feed: %s",
        name,
    )

    try:

        timeout = aiohttp.ClientTimeout(total=35)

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

            log.warning(
                "No entries found in feed: %s",
                name,
            )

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

            entries_to_process = entries[
                :INITIAL_PUBLISH_LIMIT
            ]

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
        failed_count = 0
        attempted_count = 0

        for entry in entries_to_process:

            original_title = clean_text(
                entry.get("title", "")
            )

            if not original_title:
                continue

            if not is_relevant_entry(original_title, feed):
                continue

            key = make_fingerprint(
                original_title
            )

            if is_published(key):

                duplicate_count += 1
                continue

            if attempted_count >= MAX_NEW_ATTEMPTS_PER_FEED:
                break

            attempted_count += 1

            original_summary = clean_text(
                entry.get("summary", "")
            )

            # Detect image
            image_url = get_image(
                entry,
                feed_url,
            )

            # Detect video
            video_url = get_video(
                entry,
                feed_url,
            )

            log.info(
                "Media detected | %s | image=%s | video=%s",
                name,
                bool(image_url),
                bool(video_url),
            )

            # Publish news
            success = await publish_news(
                session,
                original_title,
                original_summary,
                image_url,
                video_url,
                name,
            )

            if success:

                save_published(
                    key,
                    original_title,
                    name,
                )

                published_count += 1

                log.info(
                    "Published Persian news: %s",
                    original_title[:120],
                )

                await asyncio.sleep(2)

            else:

                failed_count += 1

                log.warning(
                    "News not published; it will be retried: %s",
                    original_title[:120],
                )

        if first_run:
            mark_feed_initialized(name)

        log.info(
            "Feed summary | %s | published=%s | duplicates=%s | failed=%s",
            name,
            published_count,
            duplicate_count,
            failed_count,
        )

    except Exception as error:

        log.exception(
            "Feed error for %s: %s",
            name,
            error,
        )


# ==================================================
# MAIN
# ==================================================

async def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing."
        )

    timeout = aiohttp.ClientTimeout(total=50)

    headers = {
        "User-Agent": "KhabarForiNewsBot/3.0",
        "Accept": (
            "application/rss+xml, "
            "application/xml, "
            "text/xml, */*"
        ),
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
            {
                "chat_id": CHANNEL,
            },
        )

        log.info(
            "Destination channel verified: %s",
            CHANNEL,
        )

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

        log.exception(
            "Fatal error"
        )

        raise

    finally:

        db.close()
