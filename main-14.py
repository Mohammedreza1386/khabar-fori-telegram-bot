import asyncio
import hashlib
import html
import logging
import os
import re
import sqlite3
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from zoneinfo import ZoneInfo

import aiohttp
import feedparser
from PIL import Image, ImageDraw, ImageFont, ImageOps
import arabic_reshaper
from bidi.algorithm import get_display


# ============================================================
# KHABAR FORI NEWS BOT
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

CHANNEL = os.getenv(
    "DESTINATION_CHANNEL",
    "@Khabar_fori_2026",
).strip()

# Private Telegram channel used to review Instagram/Facebook posts.
SOCIAL_REVIEW_CHANNEL = os.getenv(
    "SOCIAL_REVIEW_CHANNEL",
    "-1005852128276",
).strip()

DATABASE = Path(
    os.getenv("DATABASE_PATH", "data/news.sqlite3")
)

PUBLIC_TELEGRAM_CHANNELS = [
    "AkhbarTelFori",
    "Reza_Manochehri1",
]

MAX_FEED_ENTRIES = 80
MAX_NEW_ATTEMPTS_PER_FEED = 4
INITIAL_PUBLISH_LIMIT = 3

MAX_IMAGE_SIZE = 8 * 1024 * 1024
MAX_VIDEO_SIZE = 49 * 1024 * 1024

TRANSLATION_RETRIES = 3

MAX_TOTAL_PUBLISH_PER_RUN = 10
MAX_TELEGRAM_POSTS_PER_CHANNEL = 3

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

HTTP_TIMEOUT = aiohttp.ClientTimeout(
    total=45,
    connect=15,
    sock_read=30,
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    ),
    "Accept": (
        "application/rss+xml, application/xml, "
        "text/xml, text/html, */*"
    ),
}


# ============================================================
# TEHRAN QUIET HOURS
# No news from 02:00 to 08:00
# ============================================================

TEHRAN_TZ = ZoneInfo("Asia/Tehran")


def is_publishing_time():
    now = datetime.now(TEHRAN_TZ)

    return not (
        0 <= now.hour < 7
    )


# ============================================================
# GOOGLE NEWS RSS BUILDER
# ============================================================

def google_news_feed(name, query):
    encoded = quote(query)

    return {
        "name": name,
        "url": (
            "https://news.google.com/rss/search?q="
            f"{encoded}&hl=en-US&gl=US&ceid=US:en"
        ),
    }


# ============================================================
# NEWS SOURCES
# ============================================================

FEEDS = [
        {
        "name": "تحلیل سیاسی رضا منوچهری از ایکس",
        "url": "https://rsshub.app/twitter/user/REZAMANOCHEHRI1",
    },
    # Persian sources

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
        "name": "تسنیم",
        "url": "https://www.tasnimnews.com/fa/rss",
    },
    {
        "name": "باشگاه خبرنگاران جوان",
        "url": "https://www.yjc.ir/fa/rss/allnews",
    },
    {
        "name": "خبرآنلاین",
        "url": "https://www.khabaronline.ir/rss",
    },
    {
        "name": "عصر ایران",
        "url": "https://www.asriran.com/fa/rss/allnews",
    },

    # International and Middle East

    {
        "name": "BBC Middle East",
        "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml",
    },
    {
        "name": "Al Jazeera",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
    },
    {
        "name": "Times of Israel",
        "url": "https://www.timesofisrael.com/feed/",
    },
    {
        "name": "Jerusalem Post",
        "url": "https://www.jpost.com/rss/rssfeedsfrontpage.aspx",
    },
    {
        "name": "Ynet News",
        "url": "https://www.ynetnews.com/Integration/StoryRss2.xml",
    },
    {
        "name": "کانال ۱۴ اسرائیل",
        "url": "https://www.c14.co.il/feed/",
    },
    {
        "name": "France 24",
        "url": "https://www.france24.com/en/middle-east/rss",
    },
    {
        "name": "The Guardian Middle East",
        "url": "https://www.theguardian.com/world/middleeast/rss",
    },

    # American media

    google_news_feed(
        "Axios",
        "site:axios.com",
    ),
    google_news_feed(
        "Associated Press",
        "site:apnews.com",
    ),
    google_news_feed(
        "NPR",
        "site:npr.org",
    ),
    google_news_feed(
        "CNN",
        "site:cnn.com",
    ),
    google_news_feed(
        "CBS News",
        "site:cbsnews.com",
    ),
    google_news_feed(
        "NBC News",
        "site:nbcnews.com",
    ),
    google_news_feed(
        "ABC News",
        "site:abcnews.go.com",
    ),
    google_news_feed(
        "Fox News",
        "site:foxnews.com",
    ),
    # Direct international feeds (not Google News aggregations)
    {
        "name": "The New York Times",
        "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml",
    },
    {
        "name": "TASS",
        "url": "https://tass.com/rss/v2.xml",
    },
    {
        "name": "RIA Novosti",
        "url": "https://ria.ru/export/rss2/archive/index.xml",
    },
    {
        "name": "The Moscow Times",
        "url": "https://www.themoscowtimes.com/rss/news",
    },
    google_news_feed(
        "The Washington Post",
        "site:washingtonpost.com",
    ),
    google_news_feed(
        "Politico",
        "site:politico.com",
    ),
    google_news_feed(
        "CNBC",
        "site:cnbc.com",
    ),
    google_news_feed(
        "Bloomberg",
        "site:bloomberg.com",
    ),
    google_news_feed(
        "The Hill",
        "site:thehill.com",
    ),
    google_news_feed(
        "USA Today",
        "site:usatoday.com",
    ),
    google_news_feed(
        "Wall Street Journal",
        "site:wsj.com",
    ),
    google_news_feed(
        "Los Angeles Times",
        "site:latimes.com",
    ),

    # Topic-based news

    google_news_feed(
        "Google News Middle East",
        "Middle East OR Israel OR Palestine OR Gaza "
        "OR Lebanon OR Syria OR Iraq OR Yemen",
    ),
    google_news_feed(
        "Google News Iran",
        "Iran OR Tehran OR Iranian",
    ),
    google_news_feed(
        "Google News Israel Palestine",
        "Israel OR Palestine OR Gaza OR West Bank",
    ),
    google_news_feed(
        "Google News World",
        "World news OR international breaking news",
    ),
    google_news_feed(
        "Google News Economy",
        "Economy OR markets OR inflation OR oil OR dollar",
    ),
    google_news_feed(
        "Google News Technology",
        "Technology OR artificial intelligence OR cybersecurity",
    ),
    google_news_feed(
        "Google News Sports",
        "Football OR soccer OR basketball OR tennis",
    ),

    # Focused coverage: Qeshm, Hormozgan, Persian Gulf and regional incidents.
    google_news_feed(
        "Google News Qeshm and Hormozgan",
        '"Qeshm" OR "Qeshm Island" OR Hormozgan OR "Bandar Abbas"',
    ),
    google_news_feed(
        "Google News Iran Security Incidents",
        'Iran AND (attack OR strike OR explosion OR incident OR security)',
    ),
    google_news_feed(
        "Google News Persian Gulf Incidents",
        '("Persian Gulf" OR Bahrain OR Kuwait OR UAE OR Oman) '
        'AND (attack OR strike OR explosion OR incident)',
    ),
    google_news_feed(
        "Google News Strait of Hormuz",
        '"Strait of Hormuz" AND (incident OR attack OR strike OR security)',
    ),
    google_news_feed(
        "Google News Regional Attacks",
        '(Iran OR Israel OR Lebanon OR Syria OR Iraq OR Yemen) '
        'AND (attack OR airstrike OR strike OR explosion)',
    ),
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
    "دویچه وله",
    "Deutsche Welle",
    "Reuters",
    "رویترز",
    "CNN",
    "Al Jazeera",
    "الجزیره",
    "Associated Press",
    "AP News",
    "Axios",
    "NPR",
    "CBS News",
    "NBC News",
    "ABC News",
    "Fox News",
    "The New York Times",
    "The Washington Post",
    "Politico",
    "Bloomberg",
    "CNBC",
    "Google News",
    "گوگل نیوز",
    "خبرگزاری مهر",
    "خبرگزاری تسنیم",
    "تسنیم",
    "ایسنا",
    "خبرآنلاین",
    "عصر ایران",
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
        r"https?://\S+|www\.\S+",
        "",
        value,
        flags=re.I,
    )

    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def normalize_israel_wording(value):
    """Use the requested neutral wording consistently in published text."""
    value = str(value or "")
    return re.sub(
        r"رژیم\\s+صهیونیستی|رژیم\\s+صهيونيستي|رژیم\\s+صهیونسیتی",
        "اسرائیل",
        value,
        flags=re.I,
    )


def remove_source_names(text, feed_name=""):
    text = clean_text(text)

    for name in SOURCE_NAMES:
        text = re.sub(
            re.escape(name),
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
    return normalize_israel_wording(remove_source_names(value))


def clean_summary(value):
    return normalize_israel_wording(remove_source_names(value))


def has_persian_text(text):
    return bool(
        re.search(r"[آ-ی]", str(text or ""))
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
# TRANSLATION
# ============================================================

async def translate_to_persian(
    session,
    text,
    feed_name="",
):
    text = clean_text(text)

    if not text:
        return ""

    persian_count = len(
        re.findall(r"[آ-ی]", text)
    )

    latin_count = len(
        re.findall(r"[A-Za-z]", text)
    )

    if (
        persian_count > 0
        and latin_count < max(5, persian_count * 0.20)
    ):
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
            ) as response:

                if response.status >= 500 or response.status == 429:
                    if attempt < TRANSLATION_RETRIES:
                        await asyncio.sleep(2 ** (attempt + 1))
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

            translated = clean_text(translated)

            if not has_persian_text(translated):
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
                "Translation attempt failed: %s",
                error,
            )

            if attempt < TRANSLATION_RETRIES:
                await asyncio.sleep(2 ** (attempt + 1))

    return ""


async def translate_to_english(session, text):
    """Translate text to English for the social-media review package."""
    text = clean_text(text)
    if not text:
        return ""

    params = {
        "client": "gtx",
        "sl": "auto",
        "tl": "en",
        "dt": "t",
        "q": text[:4500],
    }

    try:
        async with session.get(
            "https://translate.googleapis.com/translate_a/single",
            params=params,
        ) as response:
            response.raise_for_status()
            data = await response.json(content_type=None)

        translated = "".join(
            part[0] for part in data[0] if part and part[0]
        )
        return clean_text(translated)
    except Exception as error:
        log.warning("English translation failed: %s", error)
        return text


# ============================================================
# END OF PART 1
# ============================================================
# ============================================================
# VIDEO EXTRACTOR
# ============================================================

from video_extractor import download_video_from_page


# ============================================================
# ENTRY ORDER
# ============================================================

def newest_first(entries):
    entries = list(entries)

    entries.sort(
        key=lambda entry: (
            entry.get("published_parsed") is not None,
            tuple(entry.get("published_parsed") or ()),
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

    return not any(
        word in parsed.path.lower()
        for word in (
            "avatar",
            "logo",
            "icon",
            "placeholder",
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

        if media_type and not media_type.startswith("image/"):
            if not re.search(
                r"\.(jpg|jpeg|png|webp)(?:$|[?#])",
                url,
                re.I,
            ):
                return

        if valid_image_url(url):
            try:
                score = int(width or 0)
            except (ValueError, TypeError):
                score = 0

            candidates.append((score, url))

    for item in entry.get("media_content", []):
        add(
            item.get("url"),
            item.get("type"),
            item.get("width"),
        )

    for item in entry.get("media_thumbnail", []):
        add(
            item.get("url"),
            "image/jpeg",
            item.get("width"),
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

    values = [
        item.get("value", "")
        for item in entry.get("content", [])
    ]

    values.extend([
        entry.get("summary", ""),
        entry.get("description", ""),
    ])

    for value in values:
        for url in re.findall(
            r'<img[^>]+(?:src|data-src)=["\']([^"\']+)',
            value or "",
            re.I,
        ):
            add(url, "image/jpeg")

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    return candidates[0][1]


# ============================================================
# VIDEO DETECTION
# ============================================================

def get_video(entry, feed_url):
    candidates = []

    def add(url):
        if not url:
            return

        url = urljoin(
            feed_url,
            str(url).strip(),
        )

        if url.startswith(("http://", "https://")):
            candidates.append(url)

    for item in entry.get("media_content", []):
        url = item.get("url")
        media_type = str(
            item.get("type") or ""
        ).lower()

        if (
            media_type.startswith("video/")
            or re.search(
                r"\.(mp4|m4v|mov|m3u8|webm)(?:$|[?#])",
                str(url or ""),
                re.I,
            )
        ):
            add(url)

    for item in entry.get("enclosures", []):
        url = item.get("href") or item.get("url")
        media_type = str(
            item.get("type") or ""
        ).lower()

        if (
            media_type.startswith("video/")
            or re.search(r"\.(mp4|m4v|mov|m3u8|webm)(?:$|[?#])", str(url or ""), re.I)
        ):
            add(url)

    for item in entry.get("links", []):
        url = item.get("href") or item.get("url")
        media_type = str(item.get("type") or "").lower()
        rel = str(item.get("rel") or "").lower()
        if media_type.startswith("video/") or (
            rel == "enclosure"
            and re.search(r"\.(mp4|m4v|mov|m3u8|webm)(?:$|[?#])", str(url or ""), re.I)
        ):
            add(url)

    for value in [
        item.get("value", "")
        for item in entry.get("content", [])
    ] + [
        entry.get("summary", ""),
        entry.get("description", ""),
    ]:
        for url in re.findall(
            r'<(?:video|source)[^>]+(?:src|data-src|data-video-src)=["\']([^"\']+)["\']',
            value or "",
            re.I,
        ):
            add(url)

    unique = list(dict.fromkeys(candidates))

    return unique[0] if unique else None


# ============================================================
# MEDIA VALIDATION
# ============================================================

def valid_image_bytes(data):
    if not data:
        return False

    return data.startswith((
        b"\xff\xd8\xff",
        b"\x89PNG\r\n\x1a\n",
        b"GIF87a",
        b"GIF89a",
    )) or (
        data.startswith(b"RIFF")
        and data[8:12] == b"WEBP"
    )


def valid_video_bytes(data):
    return bool(
        data
        and len(data) >= 12
        and (
            data[4:8] == b"ftyp"
            or data.startswith(b"\x47")
        )
    )


# ============================================================
# IMAGE DOWNLOAD
# ============================================================

async def download_image(session, image_url):
    if not image_url:
        return None

    try:
        async with session.get(
            image_url,
            allow_redirects=True,
        ) as response:

            if response.status != 200:
                return None

            content_type = response.headers.get(
                "Content-Type",
                "",
            ).lower()

            if not content_type.startswith("image/"):
                return None

            data = await response.read()

            if len(data) > MAX_IMAGE_SIZE:
                return None

            if not valid_image_bytes(data):
                return None

            return data

    except Exception as error:
        log.warning(
            "Image download failed: %s",
            error,
        )

    return None


# ============================================================
# WATERMARK
# ============================================================

WATERMARK_PATH = Path(
    "assets/khabar_fori_watermark.jpg"
)


def apply_watermark(image_bytes):
    if not image_bytes:
        return None

    if not WATERMARK_PATH.exists():
        return image_bytes

    try:
        with Image.open(BytesIO(image_bytes)) as source:
            base = source.convert("RGBA")

        with Image.open(WATERMARK_PATH) as source_logo:
            logo = source_logo.convert("RGBA")

        size = min(logo.size)

        left = (logo.width - size) // 2
        top = (logo.height - size) // 2

        logo = logo.crop((
            left,
            top,
            left + size,
            top + size,
        ))

        mask = Image.new("L", logo.size, 0)

        ImageDraw.Draw(mask).ellipse(
            (0, 0, size - 1, size - 1),
            fill=255,
        )

        logo.putalpha(mask)

        logo_size = max(
            60,
            int(base.width * 0.16),
        )

        logo = logo.resize(
            (logo_size, logo_size),
            Image.Resampling.LANCZOS,
        )

        margin = max(
            15,
            int(base.width * 0.025),
        )

        base.alpha_composite(
            logo,
            (
                base.width - logo_size - margin,
                base.height - logo_size - margin,
            ),
        )

        output = BytesIO()

        base.convert("RGB").save(
            output,
            format="JPEG",
            quality=93,
            optimize=True,
        )

        return output.getvalue()

    except Exception:
        log.exception(
            "Watermark processing failed."
        )

        return image_bytes


# ============================================================
# SOCIAL MEDIA GRAPHIC TEMPLATE (Instagram / Facebook)
# ============================================================

SOCIAL_WIDTH = 1080
SOCIAL_HEIGHT = 1350  # 4:5 portrait format
SOCIAL_LOGO_PATH = Path("assets/khabar_fori_logo.png")


def _social_font(size, bold=False):
    """Load a real Persian-capable font; never fall back to Pillow's bitmap font."""
    bundled = Path("assets/fonts")
    if bold:
        candidates = [
            bundled / "NotoKufiArabic-Bold.ttf",
            bundled / "NotoNaskhArabic-Bold.ttf",
            Path("/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf"),
            Path("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ]
    else:
        candidates = [
            bundled / "NotoKufiArabic-Regular.ttf",
            bundled / "NotoNaskhArabic-Regular.ttf",
            Path("/usr/share/fonts/truetype/noto/NotoKufiArabic-Regular.ttf"),
            Path("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]

    for font_path in candidates:
        try:
            if font_path.is_file():
                # Persian text is already reshaped and BiDi-ordered by _rtl_text().
                # BASIC prevents Pillow/RAQM from applying a second RTL pass.
                return ImageFont.truetype(
                    str(font_path),
                    size,
                    layout_engine=ImageFont.Layout.BASIC,
                )
        except Exception:
            log.warning("Could not load social font: %s", font_path)

    raise RuntimeError(
        "No Persian-capable font found. Add NotoKufiArabic-Regular.ttf and "
        "NotoKufiArabic-Bold.ttf to assets/fonts/ or install fonts-noto-core."
    )


def _rtl_text(text):
    """Shape Persian/Arabic text and apply bidi ordering without Pillow RAQM."""
    text = str(text or "")
    if not text:
        return ""
    return get_display(arabic_reshaper.reshape(text))


def _wrap_rtl(draw, text, font, max_width):
    words = clean_text(text).split()
    lines = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        visual_candidate = _rtl_text(candidate)
        width = draw.textbbox((0, 0), visual_candidate, font=font)[2]
        if width <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def create_social_graphic(image_bytes, title, summary=""):
    """Create a branded 4:5 navy/red post image for Instagram and Facebook."""
    width, height = SOCIAL_WIDTH, SOCIAL_HEIGHT
    navy = (10, 22, 43)
    red = (220, 35, 48)
    white = (255, 255, 255)
    muted = (211, 220, 233)

    canvas = Image.new("RGB", (width, height), navy)
    draw = ImageDraw.Draw(canvas)

    # Header strip with the official Khabar Fori image logo.
    draw.rectangle((0, 0, width, 155), fill=navy)
    draw.rectangle((0, 0, 18, 155), fill=red)
    logo_font = _social_font(54, bold=True)
    small_font = _social_font(25, bold=False)

    # Keep the logo file in the repository at assets/khabar_fori_logo.png.
    if SOCIAL_LOGO_PATH.exists():
        try:
            with Image.open(SOCIAL_LOGO_PATH) as logo_source:
                official_logo = logo_source.convert("RGBA")
            official_logo.thumbnail((124, 124), Image.Resampling.LANCZOS)
            logo_x = 48
            logo_y = (155 - official_logo.height) // 2
            canvas.paste(official_logo, (logo_x, logo_y), official_logo)
        except Exception:
            log.exception("Could not load the official social logo.")

    draw.text((width - 55, 34), _rtl_text("خبر فوری"), font=logo_font, fill=white, anchor="ra")
    draw.text((width - 58, 103), "KHABAR FORI", font=small_font, fill=(220, 225, 235), anchor="ra")

    # Main news photograph: enlarged from 635px to exactly 725px.
    # The header keeps the official logo and Khabar Fori title unchanged.
    photo_top, photo_bottom = 155, 880
    if image_bytes:
        try:
            with Image.open(BytesIO(image_bytes)) as source:
                photo = ImageOps.fit(source.convert("RGB"), (width, photo_bottom-photo_top), method=Image.Resampling.LANCZOS)
            canvas.paste(photo, (0, photo_top))
        except Exception:
            draw.rectangle((0, photo_top, width, photo_bottom), fill=(35, 48, 68))
    else:
        draw.rectangle((0, photo_top, width, photo_bottom), fill=(35, 48, 68))
        draw.text((width//2, (photo_top+photo_bottom)//2), "KHABAR FORI", font=_social_font(58, True), fill=white, anchor="mm")

    # Red divider and headline panel.
    draw.rectangle((0, photo_bottom, width, photo_bottom+12), fill=red)
    panel_top = photo_bottom + 12
    draw.rectangle((0, panel_top, width, height), fill=navy)
    draw.rounded_rectangle((width-170, panel_top+45, width-55, panel_top+105), radius=16, fill=red)
    draw.text((width-112, panel_top+75), _rtl_text("خبر فوری"), font=_social_font(25, True), fill=white, anchor="mm")

    # Compact lower panel to preserve the headline and footer after enlarging
    # the photograph. The title remains prominent and the logo stays in the header.
    title_font = _social_font(43, bold=True)
    title_lines = _wrap_rtl(draw, title, title_font, width-120)[:4]
    y = panel_top + 125
    for line in title_lines:
        if y > height - 155:
            break
        draw.text((width-60, y), _rtl_text(line), font=title_font, fill=white, anchor="ra")
        y += 59

    if summary and y < height - 150:
        summary_font = _social_font(25, bold=False)
        summary_lines = _wrap_rtl(draw, summary, summary_font, width-130)[:2]
        y += 8
        for line in summary_lines:
            if y > height-125:
                break
            draw.text((width-65, y), _rtl_text(line), font=summary_font, fill=muted, anchor="ra")
            y += 38

    draw.rectangle((55, height-92, width-55, height-88), fill=red)
    footer_font = _social_font(25, bold=True)
    draw.text((width-60, height-48), "@Khabar_fori_2026", font=footer_font, fill=white, anchor="ra")

    output = BytesIO()
    canvas.save(output, format="JPEG", quality=92, optimize=True)
    return output.getvalue()


# ============================================================
# DIRECT VIDEO DOWNLOAD
# ============================================================

async def download_direct_video(session, video_url):
    if not video_url:
        return None

    try:
        async with session.get(
            video_url,
            allow_redirects=True,
        ) as response:

            if response.status != 200:
                return None

            content_type = response.headers.get(
                "Content-Type",
                "",
            ).lower()

            if (
                "mpegurl" in content_type
                or "application/vnd.apple.mpegurl" in content_type
            ):
                return None

            if not (
                content_type.startswith("video/")
                or content_type == "application/octet-stream"
            ):
                return None

            data = await response.read()

            if len(data) > MAX_VIDEO_SIZE:
                return None

            if not valid_video_bytes(data):
                return None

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
    target = video_url or article_url

    if not target:
        return None

    try:
        data = await asyncio.wait_for(
            asyncio.to_thread(
                download_video_from_page,
                target,
                MAX_VIDEO_SIZE,
            ),
            timeout=110,
        )

        if (
            data
            and len(data) <= MAX_VIDEO_SIZE
            and valid_video_bytes(data)
        ):
            return data

    except asyncio.TimeoutError:
        log.warning(
            "Video extraction timed out."
        )

    except Exception:
        log.exception(
            "Video extraction failed."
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

    for attempt in range(5):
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

                timeout = aiohttp.ClientTimeout(
                    total=100,
                    connect=20,
                    sock_read=70,
                )

                async with session.post(
                    url,
                    data=form,
                    timeout=timeout,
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

            if response.status >= 500:
                if attempt < 4:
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
                "Telegram attempt %s/5 failed: %s",
                attempt + 1,
                error,
            )

            if attempt < 4:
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
# NEWS CATEGORY
# ============================================================

def get_category(title, source=""):
    text = f"{title} {source}".lower()

    categories = [
        (
            "خاورمیانه",
            r"iran|iranian|israel|palestine|gaza|"
            r"lebanon|syria|iraq|yemen|middle east|"
            r"ایران|اسرائیل|فلسطین|غزه|لبنان|سوریه|عراق|یمن",
        ),
        (
            "سیاست آمریکا",
            r"white house|trump|congress|senate|"
            r"election|president|washington|"
            r"کاخ سفید|ترامپ|کنگره|سنا|انتخابات",
        ),
        (
            "اقتصاد",
            r"economy|market|stock|inflation|dollar|"
            r"oil|اقتصاد|بازار|بورس|تورم|دلار|نفت",
        ),
        (
            "فناوری",
            r"technology|artificial intelligence|"
            r"software|فناوری|هوش مصنوعی|اینترنت",
        ),
        (
            "ورزش",
            r"football|soccer|basketball|tennis|"
            r"فوتبال|بسکتبال|تنیس|ورزش",
        ),
    ]

    for category, pattern in categories:
        if re.search(pattern, text, re.I):
            return category

    return "بین‌الملل"


# ============================================================
# CUSTOM NEWS FORMAT
# ============================================================

def get_category_emoji(category):
    """Return a topic emoji for the news details heading."""
    emojis = {
        "خاورمیانه": "🌍",
        "سیاست آمریکا": "🏛️",
        "اقتصاد": "💰",
        "فناوری": "💻",
        "ورزش": "⚽",
        "بین‌الملل": "🌐",
    }
    return emojis.get(category, "📰")


def format_news_message(title, summary, source):
    """Build the requested Khabar Fori Telegram post format."""
    title = clean_text(title)
    summary = clean_text(summary)

    category = get_category(title, source)
    hashtag = html.escape(category.replace(" ", "_"))

    message = f"<b>{html.escape(title)}</b>"

    if summary and summary.casefold() != title.casefold():
        safe_summary = html.escape(summary)
        message += (
            "\n\n🌐 <b>جزئیات خبر:</b>\n"
            f"<blockquote>{safe_summary}</blockquote>\n"
            "🔴📰"
        )

    message += (
        f"\n\n#{hashtag}"
        "\n\n━━━━━━━━━━━━"
        "\n\n🔔 برای دنبال کردن تازه‌ترین اخبار ایران و جهان، خبر فوری را دنبال کنید."
        "\n\n🔴 @Khabar_fori_2026"
    )
    return message


# ============================================================
# SEND TEXT
# ============================================================

async def send_text(session, message):
    chunks = [
        message[i:i + 3900]
        for i in range(0, len(message), 3900)
    ]

    for chunk in chunks:
        await telegram_request(
            session,
            "sendMessage",
            {
                "chat_id": CHANNEL,
                "text": chunk,
                "parse_mode": "HTML",
                "link_preview_options": {
                    "is_disabled": True,
                },
            },
        )


# ============================================================
# SOCIAL MEDIA REVIEW CHANNEL
# ============================================================

async def send_social_review_package(
    session,
    title_fa,
    summary_fa,
    original_title,
    original_summary,
    image_bytes=None,
):
    """Send an approval-ready Instagram/Facebook package to a private channel."""
    if not SOCIAL_REVIEW_CHANNEL or SOCIAL_REVIEW_CHANNEL == CHANNEL:
        return

    category = get_category(title_fa)

    hashtag = html.escape(category.replace(" ", "_"))
    persian_caption = f"<b>{html.escape(clean_text(title_fa))}</b>"
    if summary_fa and summary_fa.casefold() != title_fa.casefold():
        persian_caption += (
            "\n\n🌐 <b>جزئیات خبر:</b>\n"
            f"<blockquote>{html.escape(clean_text(summary_fa))}</blockquote>\n"
            "🔴📰"
        )
    persian_caption += (
        f"\n\n#{hashtag}"
        "\n\n━━━━━━━━━━━━"
        "\n\n🔔 برای دنبال کردن تازه‌ترین اخبار ایران و جهان، خبر فوری را دنبال کنید."
        "\n\n🔴 @Khabar_fori_2026"
    )

    english_source = " ".join(
        part for part in (original_title, original_summary) if part
    ).strip()
    english_caption = await translate_to_english(session, english_source)
    if not english_caption:
        english_caption = original_title or title_fa

    # Captions are sent without the unwanted Persian/English caption headings.
    package_text = (
        "📲 بسته آماده انتشار در اینستاگرام و فیسبوک\n"
        "━━━━━━━━━━━━\n\n"
        f"{persian_caption}\n\n"
        "━━━━━━━━━━━━\n\n"
        f"{english_caption}\n\n"
        "━━━━━━━━━━━━\n"
        "وضعیت: در انتظار بررسی و انتشار دستی در Meta Business Suite"
    )

    if image_bytes:
        await telegram_request(
            session,
            "sendPhoto",
            {
                "chat_id": SOCIAL_REVIEW_CHANNEL,
                "caption": "📸 تصویر آماده بررسی برای اینستاگرام و فیسبوک",
            },
            image=image_bytes,
        )

    chunks = [
        package_text[i:i + 3900]
        for i in range(0, len(package_text), 3900)
    ]
    for chunk in chunks:
        await telegram_request(
            session,
            "sendMessage",
            {
                "chat_id": SOCIAL_REVIEW_CHANNEL,
                "text": chunk,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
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
    original_title = clean_text(title)
    original_summary = clean_text(summary)

    title = await translate_to_persian(
        session,
        title,
        feed_name,
    )

    if not title or not has_persian_text(title):
        log.warning(
            "News rejected: title translation failed."
        )
        return False

    summary = await translate_to_persian(
        session,
        summary,
        feed_name,
    )

    # Apply the requested wording after translation too, so both Persian
    # and translated international items use the same terminology.
    title = normalize_israel_wording(title)
    summary = normalize_israel_wording(summary)

    message = format_news_message(
        title,
        summary,
        feed_name,
    )

    is_analysis = (
        feed_name == "Telegram: Reza_Manochehri1"
        or "#تحلیل" in f"{title}\n{summary}"
    )

    if is_analysis:
        message = (
            "🔴 <b>تحلیل سیاسی</b>\n"
            "<b>رضا منوچهری | تحلیلگر سیاسی:</b>\n\n"
            + message
        )
    elif feed_name == "کانال ۱۴ اسرائیل":
        message = (
            "📰 <b>منبع: کانال ۱۴ اسرائیل</b>\n\n"
            + message
        )

    # Keep Telegram's existing image treatment separate from the branded
    # Instagram/Facebook artwork. The social graphic uses a 4:5 navy/red layout.
    downloaded_image = await download_image(session, image_url)
    telegram_image_bytes = (
        apply_watermark(downloaded_image) if downloaded_image else None
    )
    social_image_bytes = create_social_graphic(
        downloaded_image,
        title,
        summary,
    )

    try:
        await send_social_review_package(
            session=session,
            title_fa=title,
            summary_fa=summary,
            original_title=original_title,
            original_summary=original_summary,
            image_bytes=social_image_bytes,
        )
        log.info("Social review package sent.")
    except Exception:
        # A review-channel problem must never stop the existing Telegram publisher.
        log.exception("Could not send social review package.")

    # VIDEO FIRST

    video_bytes = None

    if video_url:
        video_bytes = await download_direct_video(
            session,
            video_url,
        )

    if not video_bytes:
        video_bytes = await extract_video(
            video_url,
            article_url,
        )

    if video_bytes:
        try:
            caption = message

            if len(caption) > 1024:
                caption = html.escape(clean_text(title)) + FOOTER

            await telegram_request(
                session,
                "sendVideo",
                {
                    "chat_id": CHANNEL,
                    "caption": caption,
                    "parse_mode": "HTML",
                    "supports_streaming": "true",
                },
                video=video_bytes,
            )

            if len(message) > 1024:
                await send_text(
                    session,
                    message,
                )

            log.info(
                "Video news published."
            )

            return True

        except Exception:
            log.exception(
                "Video publishing failed."
            )

    # IMAGE SECOND

    image_bytes = telegram_image_bytes

    if image_bytes:
        try:
            caption = message

            if len(caption) > 1024:
                caption = html.escape(clean_text(title)) + FOOTER

            await telegram_request(
                session,
                "sendPhoto",
                {
                    "chat_id": CHANNEL,
                    "caption": caption,
                    "parse_mode": "HTML",
                },
                image=image_bytes,
            )

            if len(message) > 1024:
                await send_text(
                    session,
                    message,
                )

            log.info(
                "Image news published."
            )

            return True

        except Exception:
            log.exception(
                "Image publishing failed."
            )

    # TEXT FALLBACK

    await send_text(
        session,
        message,
    )

    log.info(
        "Text-only news published."
    )

    return True


# ============================================================
# END OF PART 2
# ============================================================
# ============================================================
# GLOBAL PUBLISH COUNTER
# ============================================================

published_this_run = 0


# ============================================================
# GOOGLE NEWS FILTERS
# ============================================================

GOOGLE_FILTERS = {
    "Google News Middle East": re.compile(
        r"middle east|israel|palestine|gaza|lebanon|"
        r"syria|iraq|yemen|iran",
        re.I,
    ),

    "Google News Iran": re.compile(
        r"iran|iranian|tehran",
        re.I,
    ),

    "Google News Israel Palestine": re.compile(
        r"israel|israeli|palestine|palestinian|"
        r"gaza|west bank",
        re.I,
    ),

    "Google News Qeshm and Hormozgan": re.compile(
        r"qeshm|hormozgan|bandar abbas|persian gulf",
        re.I,
    ),

    "Google News Iran Security Incidents": re.compile(
        r"iran|iranian|tehran|qeshm|hormozgan|bandar abbas",
        re.I,
    ),

    "Google News Persian Gulf Incidents": re.compile(
        r"persian gulf|bahrain|kuwait|uae|united arab emirates|oman",
        re.I,
    ),

    "Google News Strait of Hormuz": re.compile(
        r"strait of hormuz|hormuz|persian gulf",
        re.I,
    ),

    "Google News Regional Attacks": re.compile(
        r"iran|iranian|israel|israeli|lebanon|syria|iraq|yemen",
        re.I,
    ),
}


def is_relevant_entry(title, feed):
    pattern = GOOGLE_FILTERS.get(
        feed.get("name", "")
    )

    if pattern is None:
        return True

    return bool(
        pattern.search(title)
    )


# ============================================================
# SPLIT NEWS TITLE AND SUMMARY
# ============================================================

def split_news_text(text):
    text = clean_text(text)

    if not text:
        return "", ""

    parts = re.split(
        r"(?<=[.!؟])\s+",
        text,
        maxsplit=1,
    )

    if len(parts) == 2 and len(parts[0]) >= 20:
        title = parts[0]
        summary = parts[1]
    else:
        title = text[:160].strip()
        summary = text[160:].strip()

    if len(title) < 12:
        title = text[:160].strip()
        summary = text[160:].strip()

    return title, summary


# ============================================================
# PUBLIC TELEGRAM CHANNEL SCRAPER
# ============================================================

def extract_telegram_messages(page_html, channel):
    messages = []

    marker = 'class="tgme_widget_message_wrap'

    chunks = page_html.split(marker)

    for chunk in chunks[1:]:

        post_match = re.search(
            r'data-post=["\']([^"\']+)["\']',
            chunk,
            re.I,
        )

        if not post_match:
            continue

        post_id = post_match.group(1)

        text_match = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>'
            r'(.*?)</div>',
            chunk,
            re.I | re.S,
        )

        if not text_match:
            continue

        raw_text = text_match.group(1)

        text = clean_text(raw_text)

        # Do not repost content explicitly attributed to Tabnak.
        if re.search(r"تابناک|tabnak\.ir", text, re.I):
            continue

        if not text or len(text) < 20:
            continue

        # IMAGE

        image_url = None

        image_match = re.search(
            r'background-image:\s*url\([\'"]?([^\'")]+)',
            chunk,
            re.I,
        )

        if image_match:
            image_url = image_match.group(1)

        if not image_url:
            image_match = re.search(
                r'<img[^>]+src=["\']([^"\']+)["\']',
                chunk,
                re.I,
            )

            if image_match:
                image_url = image_match.group(1)

        # VIDEO

        video_url = None

        video_match = re.search(
            r'<source[^>]+(?:src|data-src|data-video-src)=["\']([^"\']+)["\']',
            chunk,
            re.I,
        )

        if video_match:
            video_url = video_match.group(1)

        if not video_url:
            video_match = re.search(
                r'<video[^>]+src=["\']([^"\']+)["\']',
                chunk,
                re.I,
            )

            if video_match:
                video_url = video_match.group(1)

        # ORIGINAL POST LINK

        article_url = (
            f"https://t.me/{channel}/"
            f"{post_id.split('/')[-1]}"
        )

        title, summary = split_news_text(text)

        messages.append({
            "title": title,
            "summary": summary,
            "image_url": image_url,
            "video_url": video_url,
            "article_url": article_url,
            "post_id": post_id,
        })

    return messages


async def read_public_telegram_channel(
    session,
    channel,
):
    global published_this_run

    feed_name = f"Telegram: {channel}"

    page_url = f"https://t.me/s/{channel}"

    log.info(
        "Checking public Telegram channel: %s",
        channel,
    )

    try:
        async with session.get(
            page_url,
            allow_redirects=True,
            timeout=HTTP_TIMEOUT,
        ) as response:

            if response.status != 200:
                log.warning(
                    "Telegram public page unavailable: %s",
                    response.status,
                )
                return

            page_html = await response.text()

        messages = extract_telegram_messages(
            page_html,
            channel,
        )

        if not messages:
            log.warning(
                "No readable public posts found: %s",
                channel,
            )
            return

        first_run = not feed_is_initialized(
            feed_name
        )

        if first_run:
            messages_to_process = messages[
                :INITIAL_PUBLISH_LIMIT
            ]
        else:
            messages_to_process = messages

        attempted = 0
        published = 0

        for item in messages_to_process:

            if published_this_run >= MAX_TOTAL_PUBLISH_PER_RUN:
                break

            if attempted >= MAX_TELEGRAM_POSTS_PER_CHANNEL:
                break

            title = clean_title(
                item["title"]
            )

            if not title:
                continue

            fingerprint = make_fingerprint(
                title
            )

            if is_published(fingerprint):
                continue

            attempted += 1

            try:
                success = await publish_news(
                    session=session,
                    title=title,
                    summary=item["summary"],
                    image_url=item["image_url"],
                    video_url=item["video_url"],
                    feed_name=feed_name,
                    article_url=item["article_url"],
                )

                if success:
                    save_published(
                        fingerprint,
                        title,
                        feed_name,
                    )

                    published += 1
                    published_this_run += 1

                    log.info(
                        "Public Telegram post published: %s",
                        item["post_id"],
                    )

            except Exception:
                log.exception(
                    "Telegram channel post publishing failed."
                )

            await asyncio.sleep(2)

        if first_run:
            mark_feed_initialized(feed_name)

        log.info(
            "Telegram channel finished: %s | Published: %s",
            channel,
            published,
        )

    except Exception:
        log.exception(
            "Public Telegram channel error: %s",
            channel,
        )


# ============================================================
# READ RSS FEED
# ============================================================

async def read_feed(session, feed):
    global published_this_run

    feed_name = feed.get(
        "name",
        "Unknown Feed",
    )

    feed_url = feed.get("url", "")

    log.info(
        "Checking RSS: %s",
        feed_name,
    )

    published_count = 0
    failed_count = 0
    attempted_count = 0

    try:
        async with session.get(
            feed_url,
            allow_redirects=True,
            timeout=HTTP_TIMEOUT,
        ) as response:

            response.raise_for_status()

            raw_data = await response.read()

        parsed = feedparser.parse(raw_data)

        if not parsed.entries:
            log.warning(
                "No RSS entries: %s",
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
            entries_to_process = entries[
                :INITIAL_PUBLISH_LIMIT
            ]

            for old_entry in entries[
                INITIAL_PUBLISH_LIMIT:
            ]:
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

            if published_this_run >= MAX_TOTAL_PUBLISH_PER_RUN:
                break

            if attempted_count >= MAX_NEW_ATTEMPTS_PER_FEED:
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

            source_meta = entry.get("source") or {}
            source_title = (
                source_meta.get("title", "")
                if isinstance(source_meta, dict)
                else str(source_meta)
            )
            raw_title = clean_text(entry.get("title", ""))
            raw_summary = clean_text(entry.get("summary", ""))
            article_host = (urlparse(article_url).hostname or "").lower()
            feed_host = (urlparse(feed_url).hostname or "").lower()

            if (
                article_host == "tabnak.ir"
                or article_host.endswith(".tabnak.ir")
                or feed_host == "tabnak.ir"
                or feed_host.endswith(".tabnak.ir")
                or re.search(r"تابناک|tabnak\.ir", source_title, re.I)
                or re.search(r"تابناک|tabnak\.ir", raw_title, re.I)
                or re.search(r"تابناک|tabnak\.ir", raw_summary, re.I)
            ):
                log.info("Blocked excluded Tabnak item: %s", article_url)
                continue

            try:
                success = await publish_news(
                    session=session,
                    title=title,
                    summary=summary,
                    image_url=image_url,
                    video_url=video_url,
                    feed_name=feed_name,
                    article_url=article_url,
                )

                if success:
                    save_published(
                        fingerprint,
                        title,
                        feed_name,
                    )

                    published_count += 1
                    published_this_run += 1

                    log.info(
                        "RSS news published: %s",
                        title[:100],
                    )

                else:
                    failed_count += 1

            except Exception:
                failed_count += 1

                log.exception(
                    "RSS publishing error: %s",
                    title[:100],
                )

            await asyncio.sleep(2)

        if first_run:
            mark_feed_initialized(feed_name)

        log.info(
            "RSS finished: %s | Published: %s | Failed: %s",
            feed_name,
            published_count,
            failed_count,
        )

    except asyncio.TimeoutError:
        log.warning(
            "RSS timeout: %s",
            feed_name,
        )

    except aiohttp.ClientError:
        log.exception(
            "RSS network error: %s",
            feed_name,
        )

    except Exception:
        log.exception(
            "RSS processing error: %s",
            feed_name,
        )


# ============================================================
# MAIN
# ============================================================

async def main():
    global published_this_run

    published_this_run = 0

    # IMPORTANT:
    # Do not publish or fetch news during quiet hours.

    if not is_publishing_time():
        now = datetime.now(TEHRAN_TZ)

        log.info(
            "Quiet hours active. Tehran time: %s. "
            "News publishing is disabled until 08:00.",
            now.strftime("%H:%M:%S"),
        )

        return

    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is missing. "
            "Set it in GitHub Actions Secrets."
        )

    async with aiohttp.ClientSession(
        timeout=HTTP_TIMEOUT,
        headers=HEADERS,
    ) as session:

        # VERIFY BOT

        me = await telegram_api(
            session,
            "getMe",
            {},
        )

        if not me:
            raise RuntimeError(
                "Telegram bot verification failed."
            )

        log.info(
            "Bot connected: @%s",
            me.get("username", "unknown"),
        )

        # VERIFY DESTINATION

        chat = await telegram_api(
            session,
            "getChat",
            {
                "chat_id": CHANNEL,
            },
        )

        if not chat:
            raise RuntimeError(
                "Destination channel verification failed."
            )

        log.info(
            "Destination verified: %s",
            CHANNEL,
        )

        # Review-channel verification is optional: failure must not stop news publishing.
        if SOCIAL_REVIEW_CHANNEL and SOCIAL_REVIEW_CHANNEL != CHANNEL:
            try:
                review_chat = await telegram_api(
                    session,
                    "getChat",
                    {"chat_id": SOCIAL_REVIEW_CHANNEL},
                )
                log.info(
                    "Social review channel verified: %s",
                    review_chat.get("title", SOCIAL_REVIEW_CHANNEL),
                )
            except Exception:
                log.exception(
                    "Social review channel is not accessible; "
                    "main Telegram publishing will continue."
                )

        # PUBLIC TELEGRAM CHANNELS

        for channel in PUBLIC_TELEGRAM_CHANNELS:

            if published_this_run >= MAX_TOTAL_PUBLISH_PER_RUN:
                break

            await read_public_telegram_channel(
                session,
                channel,
            )

        # RSS NEWS SOURCES

        for feed in FEEDS:

            if published_this_run >= MAX_TOTAL_PUBLISH_PER_RUN:
                log.info(
                    "Global publishing limit reached."
                )
                break

            await read_feed(
                session,
                feed,
            )

        log.info(
            "News run completed. Published this run: %s",
            published_this_run,
        )


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        log.info("Bot stopped.")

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
