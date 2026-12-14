
import glob
import logging
import os
import tempfile
from pathlib import Path

from yt_dlp import YoutubeDL

log = logging.getLogger("KhabarFori.Video")


def is_valid_mp4(path):
    try:
        if not os.path.isfile(path):
            return False

        if os.path.getsize(path) < 1024:
            return False

        with open(path, "rb") as file:
            header = file.read(16)

        return (
            len(header) >= 12
            and header[4:8] == b"ftyp"
        )

    except Exception:
        return False


def download_video_from_page(url, max_bytes):
    """
    Download publicly accessible news videos.

    Supports:
    - Direct MP4
    - Supported public video pages
    - Public HLS streams
    - FFmpeg conversion to MP4

    Does not support:
    - DRM protected videos
    - Login protected videos
    - Private videos
    """

    if not url or not url.startswith(
        ("https://", "http://")
    ):
        log.warning("Invalid video URL.")
        return None

    with tempfile.TemporaryDirectory(
        prefix="khabarfori_video_"
    ) as temp_dir:

        output = os.path.join(
            temp_dir,
            "news_video.%(ext)s"
        )

        options = {
            "format": (
                "bestvideo*+bestaudio/"
                "best"
            ),

            "outtmpl": output,

            "merge_output_format": "mp4",

            "postprocessors": [
                {
                    "key": "FFmpegVideoConvertor",
                    "preferedformat": "mp4",
                }
            ],

            "max_filesize": max_bytes,

            "socket_timeout": 30,

            "retries": 3,

            "fragment_retries": 3,

            "file_access_retries": 2,

            "noplaylist": True,

            "quiet": True,

            "no_warnings": True,

            "overwrites": True,

            "continuedl": False,

            "restrictfilenames": True,

            "windowsfilenames": True,

            "concurrent_fragment_downloads": 2,

            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 "
                    "(Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 "
                    "(KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"
                )
            },

        }

        try:
            log.info(
                "Starting video extraction."
            )

            with YoutubeDL(options) as ydl:

                info = ydl.extract_info(
                    url,
                    download=True,
                )

                if not info:
                    log.warning(
                        "No video information returned."
                    )
                    return None

                if info.get("_type") == "playlist":
                    log.warning(
                        "Playlists are not supported."
                    )
                    return None

                candidates = []

                # Requested download paths
                for item in (
                    info.get("requested_downloads") or []
                ):
                    path = item.get("filepath")

                    if path:
                        candidates.append(path)

                # Prepared output path
                try:
                    candidates.append(
                        ydl.prepare_filename(info)
                    )
                except Exception:
                    pass

                # Converted MP4 output
                candidates.extend(
                    glob.glob(
                        os.path.join(
                            temp_dir,
                            "news_video.*"
                        )
                    )
                )

                # Remove duplicate paths
                candidates = list(
                    dict.fromkeys(candidates)
                )

                # Prefer MP4
                candidates.sort(
                    key=lambda path: (
                        not path.lower().endswith(".mp4")
                    )
                )

                for path in candidates:

                    if not os.path.isfile(path):
                        continue

                    size = os.path.getsize(path)

                    if size > max_bytes:
                        log.warning(
                            "Video exceeds upload limit: %s bytes",
                            size,
                        )
                        continue

                    if not is_valid_mp4(path):
                        log.warning(
                            "Output is not a valid MP4: %s",
                            os.path.basename(path),
                        )
                        continue

                    with open(path, "rb") as file:
                        content = file.read(
                            max_bytes + 1
                        )

                    if (
                        len(content) <= max_bytes
                        and len(content) > 0
                    ):
                        log.info(
                            "MP4 extraction successful: %s bytes",
                            len(content),
                        )

                        return content

                log.warning(
                    "No valid MP4 output was produced."
                )

                return None

        except Exception as error:

            log.exception(
                "Video extraction failed: %s",
                error,
            )

            return None
            
