
import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import tempfile
import unicodedata
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.sessions import StringSession

load_dotenv()

# -------------------- Settings --------------------

API_ID = int(os.getenv("TG_API_ID", "0"))
API_HASH = os.getenv("TG_API_HASH", "").strip()
SESSION_STRING = os.getenv("TG_SESSION", "").strip()

DESTINATION = os.getenv(
    "DESTINATION_CHANNEL", "@Khabar_fori_2026"
).strip()

SOURCE_CHANNELS = [
    item.strip()
    for item in os.getenv("SOURCE_CHANNELS", "").split(",")
    if item.strip()
]

DATABASE_PATH = Path(
    os.getenv("DATABASE_PATH", "data/news.sqlite3")
)

FOOTER = "\n\n━━━━━━━━━━━━\n🔴 @Khabar_fori_2026"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("khabar-fori")

# -------------------- Database --------------------

DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

db = sqlite3.connect(DATABASE_PATH)
db.execute("""
CREATE TABLE IF NOT EXISTS published (
    fingerprint TEXT PRIMARY KEY,
    source TEXT,
    source_message_id INTEGER,
    published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
""")
db.commit()


def already_published(fingerprint):
    result = db.execute(
        "SELECT 1 FROM published WHERE fingerprint = ?",
        (fingerprint,),
    ).fetchone()
    return result is not None


def save_published(fingerprint, source, message_id):
    db.execute(
        """
        INSERT OR IGNORE INTO published
        (fingerprint, source, source_message_id)
        VALUES (?, ?, ?)
        """,
        (fingerprint, source, message_id),
    )
    db.commit()


# -------------------- Text cleanup --------------------

URL_PATTERN = re.compile(
    r"(https?://\S+|www\.\S+|t\.me/\S+)",
    re.IGNORECASE,
)


def clean_text(text):
    if not text:
        return ""

    text = unicodedata.normalize("NFKC", text)
    text = URL_PATTERN.sub("", text)

    lines = []
    for line in text.splitlines():
        line = re.sub(r"[\t ]+", " ", line).strip()

        if not line:
            continue

        if line.startswith("@") and len(line.split()) == 1:
            continue

        lines.append(line)

    return "\n".join(lines).strip()


def make_fingerprint(messages, text):
    normalized = re.sub(r"\s+", " ", text).strip().lower()

    media_ids = []
    for message in messages:
        media = message.media

        if not media:
            continue

        document = getattr(media, "document", None)
        photo = getattr(media, "photo", None)

        if document:
            media_ids.append(str(document.id))
        elif photo:
            media_ids.append(str(photo.id))

    # متن یکسان در منابع مختلف، تکراری محسوب می‌شود.
    # برای پیام بدون متن، شناسه رسانه و پیام استفاده می‌شود.
    if normalized:
        raw = normalized
    else:
        raw = "|".join(media_ids) or (
            f"{messages[0].chat_id}:{messages[0].id}"
        )

    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# -------------------- Telegram client --------------------

if API_ID <= 0 or not API_HASH:
    raise RuntimeError(
        "TG_API_ID و TG_API_HASH باید در تنظیمات محیط وارد شوند."
    )

if SESSION_STRING:
    client = TelegramClient(
        StringSession(SESSION_STRING),
        API_ID,
        API_HASH,
    )
else:
    client = TelegramClient(
        "data/khabar_fori",
        API_ID,
        API_HASH,
    )

publish_lock = asyncio.Lock()
destination_entity = None
source_entities = []


# -------------------- Publishing --------------------

async def publish_messages(messages):
    if not messages:
        return

    messages = sorted(messages, key=lambda item: item.id)

    # متن آلبوم معمولاً روی اولین پیام قرار دارد.
    original_text = ""
    for message in messages:
        if message.message:
            original_text = message.message
            break

    text = clean_text(original_text)

    fingerprint = make_fingerprint(messages, text)

    async with publish_lock:
        if already_published(fingerprint):
            log.info("Duplicate skipped: %s", fingerprint[:12])
            return

        source_name = "Unknown"
        try:
            source_name = messages[0].chat.title or "Telegram"
        except Exception:
            pass

        media_messages = [
            message for message in messages if message.media
        ]

        downloaded_files = []

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                # دانلود رسانه‌ها
                for index, message in enumerate(media_messages):
                    file_path = os.path.join(
                        temp_dir, f"media_{index}"
                    )

                    downloaded = await client.download_media(
                        message,
                        file=file_path,
                    )

                    if downloaded:
                        downloaded_files.append(downloaded)

                caption_text = text + FOOTER if text else FOOTER.strip()

                # انتشار رسانه یا آلبوم
                if downloaded_files:
                    if len(downloaded_files) == 1:
                        caption = (
                            caption_text[:950]
                            if len(caption_text) <= 1024
                            else ""
                        )

                        await client.send_file(
                            destination_entity,
                            downloaded_files[0],
                            caption=caption,
                            force_document=False,
                        )
                    else:
                        # تلگرام در هر آلبوم حداکثر ۱۰ رسانه می‌پذیرد.
                        first_batch = downloaded_files[:10]
                        caption = (
                            caption_text[:950]
                            if len(caption_text) <= 1024
                            else ""
                        )

                        await client.send_file(
                            destination_entity,
                            first_batch,
                            caption=caption,
                            force_document=False,
                        )

                        # اگر آلبوم بیشتر از ۱۰ رسانه داشت،
                        # باقی رسانه‌ها جداگانه ارسال می‌شوند.
                        for start in range(10, len(downloaded_files), 10):
                            batch = downloaded_files[start:start + 10]
                            await client.send_file(
                                destination_entity,
                                batch,
                                force_document=False,
                            )

                    # متن‌های طولانی را جداگانه می‌فرستیم.
                    if text and len(caption_text) > 1024:
                        await client.send_message(
                            destination_entity,
                            text + FOOTER,
                            link_preview=False,
                        )

                elif text:
                    # پیام فقط متنی
                    full_text = text + FOOTER

                    # تقسیم متن‌های طولانی
                    chunks = [
                        full_text[i:i + 4000]
                        for i in range(0, len(full_text), 4000)
                    ]

                    for chunk in chunks:
                        await client.send_message(
                            destination_entity,
                            chunk,
                            link_preview=False,
                        )
                else:
                    log.warning(
                        "Message has no usable text or downloadable media."
                    )
                    return

            # فقط پس از ارسال موفق، در دیتابیس ثبت می‌شود.
            save_published(
                fingerprint,
                source_name,
                messages[0].id,
            )

            log.info(
                "Published from %s | message %s",
                source_name,
                messages[0].id,
            )

        except Exception:
            log.exception("Publishing failed")
            raise


# -------------------- Incoming messages --------------------

async def handle_new_message(event):
    message = event.message

    # پیام‌های آلبومی را handler آلبوم مدیریت می‌کند.
    if message.grouped_id:
        return

    try:
        await publish_messages([message])
    except Exception:
        log.exception("New message handler failed")


async def handle_album(event):
    try:
        await publish_messages(event.messages)
    except Exception:
        log.exception("Album handler failed")


# -------------------- Start --------------------

async def main():
    global destination_entity, source_entities

    if not SOURCE_CHANNELS:
        raise RuntimeError(
            "SOURCE_CHANNELS خالی است؛ حداقل یک کانال منبع وارد کن."
        )

    log.info("Connecting to Telegram...")

    await client.start()

    destination_entity = await client.get_entity(DESTINATION)

    for source in SOURCE_CHANNELS:
        entity = await client.get_entity(source)
        source_entities.append(entity)
        log.info("Source added: %s", source)

    client.add_event_handler(
        handle_new_message,
        events.NewMessage(chats=source_entities),
    )

    client.add_event_handler(
        handle_album,
        events.Album(chats=source_entities),
    )

    log.info("Khabar Fori Telegram listener is running.")
    log.info("Destination: %s", DESTINATION)

    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Stopped.")
        
