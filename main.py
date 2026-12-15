import asyncio
import hashlib
import html
import logging
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import urljoin, urlparse
from io import BytesIO

import aiohttp
import feedparser
from PIL import Image, ImageDraw

from video_extractor import download_video_from_page


# ============================================================
# KHABAR FORI NEWS BOT
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

CHANNEL = os.getenv(
    "DESTINATION_CHANNEL",
    "@Khabar_fori_2026",
).strip()

DATABASE = Path(
    os.getenv("DATABASE_PATH", "data/news.sqlite3")
)

MAX_FEED_ENTRIES = 100
MAX_IMAGE_SIZE = 8 * 1024 * 1024
MAX_VIDEO_SIZE = 49 * 1024 * 1024

INITIAL_PUBLISH_LIMIT = 4
MAX_NEW_ATTEMPTS_PER_FEED = 3
TRANSLATION_RETRIES = 3

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

HTTP_TIMEOUT = aiohttp.ClientTimeout(
    total=45,
    connect=15,
    sock_read=30,
)


# ============================================================
# NEWS SOURCES
# ============================================================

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
        "name": "ایسنا",
        "url": "https://www.isna.ir/rss",
    },
    {
        "name": "خبرگزاری مهر",
        "url": "https://www.mehrnews.com/rss",
    },
    {
        "name": "خبرگزاری تسنیم",
        "url": "https://www.tasnimnews.com/fa/rss/feed/0/8/0/%D9%85%D9%87%D9%85%D8%AA%D8%B1%DB%8C%D9%86-%D8%A7%D8%AE%D8%A8%D8%A7%D8%B1-%D8%AA%D8%B3%D9%86%DB%8C%D9%85",
    },
    {
        "name": "باشگاه خبرنگاران جوان",
        "url": "https://www.yjc.ir/fa/rss/allnews",
    },
    {
        "name": "تابناک",
        "url": "https://www.tabnak.ir/fa/rss/allnews",
    },
    {
        "name": "خبرآنلاین",
        "url": "https://www.khabaronline.ir/rss",
    },
    {
        "name": "عصر ایران",
        "url": "https://www.asriran.com/fa/rss/allnews",
    },

    # INTERNATIONAL NEWS

    {
        "name": "BBC Middle East",
        "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml",
    },
    {
        "name": "Al Jazeera English",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
    },
    {
        "name": "The Times of Israel",
        "url": "https://www.timesofisrael.com/feed/",
    },
    {
        "name": "The Jerusalem Post",
        "url": "https://www.jpost.com/rss/rssfeedsfrontpage.aspx",
    },
    {
        "name": "Ynet News",
        "url": "https://www.ynetnews.com/Integration/StoryRss2.xml",
    },
    {
        "name": "France 24 Middle East",
        "url": "https://www.france24.com/en/middle-east/rss",
    },
    {
        "name": "The Guardian Middle East",
        "url": "https://www.theguardian.com/world/middleeast/rss",
    },

    # GOOGLE NEWS

    {
        "name": "گوگل نیوز ایران",
        "url": "https://news.google.com/rss/search?q=Iran+OR+Tehran&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز جهان",
        "url": "https://news.google.com/rss/search?q=World+OR+International+News&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز اقتصاد",
        "url": "https://news.google.com/rss/search?q=Economy+OR+Market+OR+Currency&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز ورزش",
        "url": "https://news.google.com/rss/search?q=Football+OR+Sport+OR+Ronaldo&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "گوگل نیوز فناوری",
        "url": "https://news.google.com/rss/search?q=Technology+OR+Artificial+Intelligence&hl=fa&gl=IR&ceid=IR:fa",
    },
    {
        "name": "Google News Middle East",
        "url": "https://news.google.com/rss/search?q=Middle+East+OR+Israel+OR+Palestine+OR+Gaza+OR+Lebanon+OR+Syria+OR+Iraq+OR+Yemen&hl=en-US&gl=US&ceid=US:en",
    },
    {
        "name": "Google News Israel Palestine",
        "url": "https://news.google.com/rss/search?q=Israel+OR+Palestine+OR+Gaza+OR+West+Bank&hl=en-US&gl=US&ceid=US:en",
    },
    {
        "name": "Google News Iran Region",
        "url": "https://news.google.com/rss/search?q=Iran+OR+Israel+OR+Lebanon+OR+Syria+OR+Iraq+OR+Yemen&hl=en-US&gl=US&ceid=US:en",
    },
]


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("KhabarFori")


# ============================================================
# DATABASE
# ============================================================

DATABASE.parent.mkdir(
    parents=True,
    exist_ok=True,
)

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


def save_published(key, title="", source=""):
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
        "INSERT OR IGNORE INTO feed_initialized VALUES (?)",
        (name,),
    )
    db.commit()


# ============================================================
# TEXT CLEANUP
# ============================================================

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
    "Al Jazeera",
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
    value = html.unescape(
        str(value or "")
    )

    value = re.sub(
        r"<(script|style).*?>.*?</\1>",
        " ",
        value,
        flags=re.I | re.S,
    )

    value = re.sub(
        r"<[^>]+>",
        " ",
        value,
    )

    value = re.sub(
        r"https?://\S+|www\.\S+|t\.me/\S+",
        "",
        value,
        flags=re.I,
    )

    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def remove_source_names(text, feed_name=""):
    text = clean_text(text)

    names = SOURCE_NAMES.copy()

    if feed_name:
        names.append(feed_name)

    for name in names:
        text = re.sub(
            re.escape(name),
            "",
            text,
            flags=re.I,
        )

    text = re.sub(
        r"(منبع خبر|منبع|Source|Via)\s*[:：]\s*[^.!؟\n،]*",
        "",
        text,
        flags=re.I,
    )

    return re.sub(
        r"\s+",
        " ",
        text,
    ).strip(" -|،؛:.")


def clean_title(value):
    return remove_source_names(value)


def clean_summary(value):
    return remove_source_names(value)


def has_persian_text(text):
    return bool(
        re.search(
            r"[آ-ی]",
            str(text or ""),
        )
    )


def make_fingerprint(title):
    normalized = clean_text(title).lower()

    normalized = re.sub(
        r"\s+",
        " ",
        normalized,
    )

    return hashlib.sha256(
        normalized.encode("utf-8")
    ).hexdigest()


# ============================================================
# PERSIAN TRANSLATION
# ============================================================

async def translate_to_persian(
    session,
    text,
    feed_name="",
):
    text = remove_source_names(
        text,
        feed_name,
    )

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
        or latin_count >= max(
            5,
            persian_count * 0.20,
        )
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

    params = {
        "client": "gtx",
        "sl": "auto",
        "tl": "fa",
        "dt": "t",
        "q": text[:4500],
    }

    for attempt in range(TRANSLATION_RETRIES + 1):
        try:
            async with session.get(
                "https://translate.googleapis.com/translate_a/single",
                params=params,
                timeout=HTTP_TIMEOUT,
            ) as response:

                if (
                    response.status == 429
                    or response.status >= 500
                ):
                    if attempt < TRANSLATION_RETRIES:
                        await asyncio.sleep(
                            2 ** (attempt + 1)
                        )
                        continue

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

            if (
                not translated
                or not has_persian_text(translated)
            ):
                return ""

            translated_persian = len(
                re.findall(r"[آ-ی]", translated)
            )

            translated_latin = len(
                re.findall(r"[A-Za-z]", translated)
            )

            if translated_latin > translated_persian:
                return ""

            db.execute(
                """
                INSERT OR REPLACE INTO translation_cache
                VALUES (?, ?)
                """,
                (source_hash, translated),
            )

            db.commit()

            return translated

        except Exception as error:
            log.warning(
                "Translation error: %s",
                error,
            )

            if attempt < TRANSLATION_RETRIES:
                await asyncio.sleep(
                    2 ** (attempt + 1)
                )

    return ""


# ============================================================
# ENTRY ORDER
# ============================================================

def newest_first(entries):
    entries = list(entries)

    entries.sort(
        key=lambda entry: (
            entry.get("published_parsed") is not None,
            tuple(
                entry.get("published_parsed") or ()
            ),
        ),
        reverse=True,
    )

    return entries


# ============================================================
# IMAGE DETECTION
# ============================================================

def valid_image_url(url):
    if not url:
        return False

    parsed = urlparse(str(url))

    if parsed.scheme not in ("http", "https"):
        return False

    path = parsed.path.lower()

    return not any(
        item in path
        for item in (
            "avatar",
            "logo",
            "icon",
            "placeholder",
            "default-image",
        )
    )


def get_image(entry, feed_url):
    candidates = []

    def add(url, media_type="", width=0):
        if not url:
            return

        url = urljoin(
            feed_url,
            str(url).strip(),
        )

        media_type = str(
            media_type or ""
        ).lower()

        if media_type.startswith("video/"):
            return

        if (
            media_type
            and not media_type.startswith("image/")
        ):
            if not re.search(
                r"\.(jpg|jpeg|png|webp)(?:$|[?#])",
                url,
                re.I,
            ):
                return

        if not valid_image_url(url):
            return

        score = 0

        try:
            score = int(width or 0)
        except (ValueError, TypeError):
            pass

        if (
            "original" in url.lower()
            or "large" in url.lower()
        ):
            score += 1000

        candidates.append(
            (score, url)
        )

    for item in entry.get("media_content", []):
        add(
            item.get("url"),
            item.get("type"),
            item.get("width", 0),
        )

    for item in entry.get("media_thumbnail", []):
        add(
            item.get("url"),
            "image/jpeg",
            item.get("width", 0),
        )

    for item in entry.get("enclosures", []):
        add(
            item.get("href") or item.get("url"),
            item.get("type"),
        )

    for item in entry.get("links", []):
        if item.get("rel") == "enclosure":
            add(
                item.get("href"),
                item.get("type"),
            )

    html_values = [
        item.get("value", "")
        for item in entry.get("content", [])
    ]

    html_values.extend([
        entry.get("summary", ""),
        entry.get("description", ""),
    ])

    for value in html_values:
        if not value:
            continue

        matches = re.findall(
            r'<img[^>]+(?:src|data-src)=["\']([^"\']+)',
            value,
            re.I,
        )

        for url in matches:
            add(
                url,
                "image/jpeg",
            )

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    unique = list(dict.fromkeys(
        item[1]
        for item in candidates
    ))

    return unique[0]


# ============================================================
# VIDEO DETECTION
# ============================================================

def get_video(entry, feed_url):
    candidates = []

    def add(url):
        if url:
            url = urljoin(
                feed_url,
                str(url).strip(),
            )

            if url.startswith(("http://", "https://")):
                candidates.append(url)

    for item in entry.get("media_content", []):
        media_url = item.get("url")
        media_type = (
            item.get("type") or ""
        ).lower()

        medium = (
            item.get("medium") or ""
        ).lower()

        if (
            media_type.startswith("video/")
            or medium == "video"
            or re.search(
                r"\.(mp4|m4v|mov|m3u8|webm)(?:$|[?#])",
                str(media_url or ""),
                re.I,
            )
        ):
            add(media_url)

    for item in entry.get("enclosures", []):
        media_url = (
            item.get("href")
            or item.get("url")
        )

        media_type = (
            item.get("type") or ""
        ).lower()

        if (
            media_type.startswith("video/")
            or re.search(
                r"\.(mp4|m4v|mov|m3u8|webm)(?:$|[?#])",
                str(media_url or ""),
                re.I,
            )
        ):
            add(media_url)

    for item in entry.get("links", []):
        media_url = item.get("href")
        media_type = (
            item.get("type") or ""
        ).lower()

        if media_type.startswith("video/"):
            add(media_url)

    html_values = [
        item.get("value", "")
        for item in entry.get("content", [])
    ]

    html_values.extend([
        entry.get("summary", ""),
        entry.get("description", ""),
    ])

    for value in html_values:
        if not value:
            continue

        matches = re.findall(
            r'<(?:video|source)[^>]+src=["\']([^"\']+)["\']',
            value,
            re.I,
        )

        for url in matches:
            add(url)

    candidates.sort(
        key=lambda url: (
            not urlparse(url).path.lower().endswith(".mp4")
        )
    )

    unique = list(dict.fromkeys(candidates))

    if unique:
        log.info(
            "Video candidate detected: %s",
            urlparse(unique[0]).path[-80:],
        )

        return unique[0]

    return None


# ============================================================
# END OF PART 1
# ============================================================
# ============================================================
# FILE VALIDATION
# ============================================================

def valid_image_bytes(data):
    if not data:
        return False

    if data.startswith((
        b"\xff\xd8\xff",
        b"\x89PNG\r\n\x1a\n",
        b"GIF87a",
        b"GIF89a",
    )):
        return True

    return (
        data.startswith(b"RIFF")
        and data[8:12] == b"WEBP"
    )


def valid_video_bytes(data):
    if not data or len(data) < 12:
        return False

    if data[4:8] == b"ftyp":
        return True

    return data.startswith(b"\x47")


# ============================================================
# MEDIA DOWNLOAD
# ============================================================

async def download_image(session, image_url):
    if not image_url:
        return None

    try:
        async with session.get(
            image_url,
            timeout=HTTP_TIMEOUT,
            allow_redirects=True,
        ) as response:

            if response.status != 200:
                log.warning(
                    "Image HTTP error: %s",
                    response.status,
                )
                return None

            content_type = response.headers.get(
                "Content-Type",
                "",
            ).lower()

            if not content_type.startswith("image/"):
                log.warning(
                    "Invalid image content type: %s",
                    content_type,
                )
                return None

            content_length = response.headers.get(
                "Content-Length"
            )

            if content_length:
                try:
                    if int(content_length) > MAX_IMAGE_SIZE:
                        log.warning("Image is too large.")
                        return None
                except ValueError:
                    pass

            data = await response.read()

            if len(data) > MAX_IMAGE_SIZE:
                log.warning("Image exceeded size limit.")
                return None

            if not valid_image_bytes(data):
                log.warning("Image validation failed.")
                return None

            log.info(
                "Image downloaded: %s bytes",
                len(data),
            )

            return data

    except Exception as error:
        log.warning(
            "Image download failed: %s",
            error,
        )

    return None


# ============================================================
# KHABAR FORI WATERMARK
# ============================================================

WATERMARK_PATH = Path(
    "assets/khabar_fori_watermark.jpg"
)


def apply_watermark(image_bytes):
    if not image_bytes:
        return None

    if not WATERMARK_PATH.exists():
        log.warning(
            "Watermark file not found; using original image."
        )
        return image_bytes

    try:
        with Image.open(
            BytesIO(image_bytes)
        ) as original:
            base = original.convert("RGBA")

        with Image.open(
            WATERMARK_PATH
        ) as logo_source:
            logo = logo_source.convert("RGBA")

        size = min(logo.size)

        left = (logo.width - size) // 2
        top = (logo.height - size) // 2

        logo = logo.crop((
            left,
            top,
            left + size,
            top + size,
        ))

        mask = Image.new(
            "L",
            (size, size),
            0,
        )

        draw = ImageDraw.Draw(mask)

        draw.ellipse(
            (0, 0, size - 1, size - 1),
            fill=255,
        )

        logo.putalpha(mask)

        logo_size = max(
            60,
            int(base.width * 0.18),
        )

        logo = logo.resize(
            (logo_size, logo_size),
            Image.Resampling.LANCZOS,
        )

        margin = max(
            15,
            int(base.width * 0.025),
        )

        x = base.width - logo_size - margin
        y = base.height - logo_size - margin

        base.alpha_composite(
            logo,
            (x, y),
        )

        output = BytesIO()

        base.convert("RGB").save(
            output,
            format="JPEG",
            quality=94,
            optimize=True,
        )

        log.info("Watermark applied.")

        return output.getvalue()

    except Exception as error:
        log.exception(
            "Watermark error: %s",
            error,
        )

        return image_bytes


# ============================================================
# DIRECT VIDEO DOWNLOAD
# ============================================================

async def download_direct_video(session, video_url):
    if not video_url:
        return None

    try:
        async with session.get(
            video_url,
            timeout=HTTP_TIMEOUT,
            allow_redirects=True,
        ) as response:

            if response.status != 200:
                log.warning(
                    "Video HTTP status: %s",
                    response.status,
                )
                return None

            content_type = response.headers.get(
                "Content-Type",
                "",
            ).lower()

            content_length = response.headers.get(
                "Content-Length"
            )

            if content_length:
                try:
                    if int(content_length) > MAX_VIDEO_SIZE:
                        log.warning(
                            "Video exceeds size limit."
                        )
                        return None
                except ValueError:
                    pass

            if (
                "mpegurl" in content_type
                or "application/vnd.apple.mpegurl" in content_type
            ):
                log.info("HLS playlist detected.")
                return None

            if not (
                content_type.startswith("video/")
                or content_type == "application/octet-stream"
            ):
                log.warning(
                    "URL is not a direct video: %s",
                    content_type,
                )
                return None

            data = await response.read()

            if len(data) > MAX_VIDEO_SIZE:
                log.warning(
                    "Video exceeded size limit."
                )
                return None

            if not valid_video_bytes(data):
                log.warning(
                    "Downloaded file is not a valid video."
                )
                return None

            log.info(
                "Direct video downloaded: %s bytes",
                len(data),
            )

            return data

    except Exception as error:
        log.warning(
            "Direct video download failed: %s",
            error,
        )

    return None


# ============================================================
# VIDEO EXTRACTION
# ============================================================

async def extract_video(video_url, article_url):
    extraction_url = video_url or article_url

    if not extraction_url:
        return None

    try:
        log.info("Starting video extraction.")

        data = await asyncio.wait_for(
            asyncio.to_thread(
                download_video_from_page,
                extraction_url,
                MAX_VIDEO_SIZE,
            ),
            timeout=110,
        )

        if not data:
            log.warning(
                "Video extractor returned no file."
            )
            return None

        if len(data) > MAX_VIDEO_SIZE:
            log.warning(
                "Extracted video is too large."
            )
            return None

        if not valid_video_bytes(data):
            log.warning(
                "Extracted video failed validation."
            )
            return None

        log.info(
            "Video extraction successful: %s bytes",
            len(data),
        )

        return data

    except asyncio.TimeoutError:
        log.warning("Video extraction timed out.")

    except Exception as error:
        log.exception(
            "Video extraction error: %s",
            error,
        )

    return None


# ============================================================
# TELEGRAM API WITH RETRIES
# ============================================================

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

    max_retries = 5

    for attempt in range(max_retries):
        try:
            if image is not None or video is not None:
                form = aiohttp.FormData()

                for key, value in (data or {}).items():
                    form.add_field(
                        key,
                        str(value),
                    )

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

                request_timeout = aiohttp.ClientTimeout(
                    total=90,
                    connect=20,
                    sock_read=60,
                )

                async with session.post(
                    url,
                    data=form,
                    timeout=request_timeout,
                ) as response:

                    result = await response.json(
                        content_type=None
                    )

            else:
                async with session.post(
                    url,
                    json=data or {},
                    timeout=HTTP_TIMEOUT,
                ) as response:

                    result = await response.json(
                        content_type=None
                    )

            if response.status >= 500:
                log.warning(
                    "Telegram server error %s on %s",
                    response.status,
                    method,
                )

                if attempt < max_retries - 1:
                    await asyncio.sleep(
                        2 ** (attempt + 1)
                    )
                    continue

                raise RuntimeError(
                    f"Telegram server error: {response.status}"
                )

            if not result.get("ok"):
                raise RuntimeError(
                    f"Telegram API error: {result}"
                )

            return result

        except (
            aiohttp.ClientError,
            asyncio.TimeoutError,
            ConnectionError,
        ) as error:

            log.warning(
                "Telegram connection attempt %s/%s failed: %s",
                attempt + 1,
                max_retries,
                error,
            )

            if attempt < max_retries - 1:
                await asyncio.sleep(
                    2 ** (attempt + 1)
                )
            else:
                raise

    raise RuntimeError(
        f"Telegram request failed: {method}"
    )


async def telegram_api(session, method, data=None):
    result = await telegram_request(
        session,
        method,
        data or {},
    )

    return result.get("result")


# ============================================================
# SEND TEXT
# ============================================================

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
                    "is_disabled": True,
                },
            },
        )


# ============================================================
# PUBLISH NEWS
# ============================================================

async def publish_news(
    session,
    title,
    summary,
    image_url,
    video_url,
    feed_name,
    article_url=None,
):
    title = await translate_to_persian(
        session,
        title,
        feed_name,
    )

    if (
        not title
        or not has_persian_text(title)
    ):
        log.warning(
            "News rejected: translation failed."
        )
        return False

    summary = await translate_to_persian(
        session,
        summary,
        feed_name,
    )

    title = remove_source_names(
        title,
        feed_name,
    )

    summary = remove_source_names(
        summary,
        feed_name,
    )

    if not title:
        return False

    message = title

    if (
        summary
        and summary.lower() != title.lower()
    ):
        message += "\n\n" + summary

    message = remove_source_names(
        message,
        feed_name,
    )

    if not has_persian_text(message):
        return False

    message += FOOTER

    # STEP 1: DIRECT VIDEO

    video_bytes = None

    if video_url:
        log.info(
            "Trying direct video download."
        )

        video_bytes = await download_direct_video(
            session,
            video_url,
        )

    # STEP 2: VIDEO EXTRACTION

    if not video_bytes:
        log.info(
            "Trying video extraction."
        )

        video_bytes = await extract_video(
            video_url,
            article_url,
        )

    # STEP 3: SEND VIDEO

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
                "SUCCESS: VIDEO PUBLISHED."
            )

            return True

        except Exception as error:
            log.exception(
                "Telegram video publishing failed: %s",
                error,
            )

    # STEP 4: DOWNLOAD IMAGE

    image_bytes = await download_image(
        session,
        image_url,
    )

    if image_bytes:
        image_bytes = apply_watermark(
            image_bytes
        )

    # STEP 5: SEND IMAGE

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

            log.info(
                "SUCCESS: IMAGE PUBLISHED."
            )

            return True

        except Exception as error:
            log.exception(
                "Telegram photo publishing failed: %s",
                error,
            )

    # STEP 6: TEXT FALLBACK

    log.info(
        "Publishing text-only news."
    )

    await send_text(
        session,
        message,
    )

    return True


# ============================================================
# END OF PART 2
# ============================================================
# ============================================================
# GOOGLE NEWS FILTERS
# ============================================================

GOOGLE_FILTERS = {
    "گوگل نیوز ایران": re.compile(
        r"ایران|تهران|استان|مجلس|دولت|وزارت|رئیس.?جمهور|سپاه|"
        r"ارتش|تحریم|برجام|نفت|خلیج فارس|مشهد|اصفهان|شیراز",
        re.I,
    ),

    "گوگل نیوز اقتصاد": re.compile(
        r"اقتصاد|بازار|ارز|دلار|یورو|طلا|سکه|بورس|بانک|تورم|"
        r"نفت|تجارت|صادرات|واردات|قیمت|سهام|سرمایه|"
        r"financial|economy|market",
        re.I,
    ),

    "گوگل نیوز ورزش": re.compile(
        r"ورزش|فوتبال|والیبال|بسکتبال|تنیس|کشتی|المپیک|لیگ|"
        r"النصر|رونالدو|مسی|نیمار|رئال|بارسلونا|منچستر|"
        r"پرسپولیس|استقلال|champions|football|soccer|"
        r"basketball|tennis|nba|ronaldo|messi",
        re.I,
    ),

    "گوگل نیوز فناوری": re.compile(
        r"فناوری|تکنولوژی|هوش مصنوعی|اینترنت|موبایل|گوشی|"
        r"اپلیکیشن|نرم.?افزار|سخت.?افزار|ربات|فضا|ماهواره|"
        r"امنیت سایبری|technology|artificial intelligence|"
        r"software|smartphone|cyber",
        re.I,
    ),

    "گوگل نیوز جهان": re.compile(
        r"جهان|بین.?الملل|آمریکا|روسیه|چین|اروپا|اسرائیل|"
        r"فلسطین|اوکراین|سازمان ملل|خاورمیانه|"
        r"world|international|global",
        re.I,
    ),

    "Google News Middle East": re.compile(
        r"middle east|israel|palestine|gaza|lebanon|syria|"
        r"iraq|yemen|iran|خاورمیانه|اسرائیل|فلسطین|غزه|"
        r"لبنان|سوریه|عراق|یمن|ایران",
        re.I,
    ),

    "Google News Israel Palestine": re.compile(
        r"israel|israeli|palestine|palestinian|gaza|"
        r"west bank|اسرائیل|فلسطین|فلسطینی|غزه|کرانه باختری",
        re.I,
    ),

    "Google News Iran Region": re.compile(
        r"iran|iranian|israel|lebanon|syria|iraq|yemen|"
        r"ایران|ایرانی|اسرائیل|لبنان|سوریه|عراق|یمن",
        re.I,
    ),
}


# ============================================================
# RELEVANCE CHECK
# ============================================================

def is_relevant_entry(title, feed):
    pattern = GOOGLE_FILTERS.get(
        feed.get("name", "")
    )

    if pattern is None:
        return True

    main_title = re.split(
        r"\s[-–—|]\s",
        title,
        maxsplit=1,
    )[0]

    if pattern.search(main_title):
        return True

    log.info(
        "Google News item filtered: %s",
        title[:100],
    )

    return False


# ============================================================
# READ RSS FEED
# ============================================================

async def read_feed(session, feed):
    feed_name = feed.get(
        "name",
        "Unknown Feed",
    )

    feed_url = feed.get("url", "")

    log.info(
        "Checking feed: %s",
        feed_name,
    )

    published_count = 0
    failed_count = 0
    duplicate_count = 0
    attempted_count = 0

    try:
        async with session.get(
            feed_url,
            timeout=HTTP_TIMEOUT,
            allow_redirects=True,
        ) as response:

            response.raise_for_status()

            raw_data = await response.read()

        parsed = feedparser.parse(raw_data)

        if not parsed.entries:
            log.warning(
                "No entries found in feed: %s",
                feed_name,
            )
            return

        entries = newest_first(
            parsed.entries[:MAX_FEED_ENTRIES]
        )

        first_run = not feed_is_initialized(
            feed_name
        )

        if first_run:
            log.info(
                "First initialization of feed: %s",
                feed_name,
            )

            entries_to_process = entries[
                :INITIAL_PUBLISH_LIMIT
            ]

            older_entries = entries[
                INITIAL_PUBLISH_LIMIT:
            ]

            for old_entry in older_entries:
                old_title = clean_title(
                    old_entry.get("title", "")
                )

                if old_title:
                    save_published(
                        make_fingerprint(old_title),
                        old_title,
                        feed_name,
                    )

        else:
            entries_to_process = entries

        for entry in entries_to_process:

            if (
                attempted_count
                >= MAX_NEW_ATTEMPTS_PER_FEED
            ):
                log.info(
                    "Feed attempt limit reached: %s",
                    feed_name,
                )
                break

            title = clean_title(
                entry.get("title", "")
            )

            if not title:
                continue

            if not is_relevant_entry(title, feed):
                continue

            fingerprint = make_fingerprint(
                title
            )

            if is_published(fingerprint):
                duplicate_count += 1
                continue

            attempted_count += 1

            summary = clean_summary(
                entry.get("summary", "")
            )

            image_url = get_image(
                entry,
                feed_url,
            )

            video_url = get_video(
                entry,
                feed_url,
            )

            article_url = (
                entry.get("link", "")
                or entry.get("id", "")
            )

            try:
                success = await publish_news(
                    session=session,
                    title=title,
                    summary=summary,
                    article_url=article_url,
                    image_url=image_url,
                    video_url=video_url,
                    feed_name=feed_name,
                )

                if success:
                    save_published(
                        fingerprint,
                        title,
                        feed_name,
                    )

                    published_count += 1

                    log.info(
                        "Published: %s",
                        title[:100],
                    )

                else:
                    failed_count += 1

                    log.warning(
                        "Publishing failed: %s",
                        title[:100],
                    )

            except Exception:
                failed_count += 1

                log.exception(
                    "Error publishing article: %s",
                    title[:100],
                )

            await asyncio.sleep(2)

        if first_run:
            mark_feed_initialized(
                feed_name
            )

        log.info(
            "Feed completed: %s | Published: %s | "
            "Failed: %s | Duplicates: %s | Attempted: %s",
            feed_name,
            published_count,
            failed_count,
            duplicate_count,
            attempted_count,
        )

    except asyncio.TimeoutError:
        log.warning(
            "Feed timeout: %s",
            feed_name,
        )

    except aiohttp.ClientError:
        log.exception(
            "Network error in feed: %s",
            feed_name,
        )

    except Exception:
        log.exception(
            "Unexpected feed error: %s",
            feed_name,
        )


# ============================================================
# MAIN
# ============================================================

async def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. "
            "Configure it in GitHub Actions Secrets."
        )

    headers = {
        "User-Agent": "KhabarForiNewsBot/5.0",
        "Accept": (
            "application/rss+xml, "
            "application/xml, "
            "text/xml, "
            "*/*"
        ),
    }

    async with aiohttp.ClientSession(
        timeout=HTTP_TIMEOUT,
        headers=headers,
    ) as session:

        # VERIFY TELEGRAM BOT

        me = await telegram_api(
            session,
            "getMe",
            {},
        )

        if not me:
            raise RuntimeError(
                "Telegram bot verification failed."
            )

        bot_username = me.get(
            "username",
            "unknown",
        )

        log.info(
            "Bot connected: @%s",
            bot_username,
        )

        # VERIFY DESTINATION CHANNEL

        chat = await telegram_api(
            session,
            "getChat",
            {
                "chat_id": CHANNEL,
            },
        )

        if not chat:
            raise RuntimeError(
                "Telegram channel verification failed. "
                "Check CHANNEL and bot permissions."
            )

        log.info(
            "Destination verified: %s",
            CHANNEL,
        )

        # PROCESS ALL NEWS FEEDS

        log.info(
            "Starting news collection from %s feeds.",
            len(FEEDS),
        )

        for feed in FEEDS:
            await read_feed(
                session,
                feed,
            )

        log.info(
            "All news feed checks completed."
        )


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        log.info(
            "Bot stopped by user."
        )

    except Exception:
        log.exception(
            "Fatal error in Khabar Fori News Bot."
        )
        raise

    finally:
        db.close()


# ============================================================
# END OF MAIN.PY
# ============================================================
