
import glob
import logging
import os
import tempfile

from yt_dlp import YoutubeDL

log = logging.getLogger("KhabarFori.Video")


def download_video_from_page(url, max_bytes):
    """
    Download a publicly accessible news video or HLS stream.
    DRM, login-protected and private media are not supported.
    """

    if not url or not url.startswith(("https://", "http://")):
        return None

    with tempfile.TemporaryDirectory() as temp_dir:
        output = os.path.join(temp_dir, "news_video.%(ext)s")

        options = {
            "format": "best[ext=mp4]/best",
            "outtmpl": output,
            "merge_output_format": "mp4",
            "max_filesize": max_bytes,
            "socket_timeout": 25,
            "retries": 1,
            "fragment_retries": 1,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "overwrites": True,
        }

        try:
            with YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=True)

                if not info:
                    return None

                candidates = []

                requested = info.get("requested_downloads") or []
                for item in requested:
                    path = item.get("filepath")
                    if path:
                        candidates.append(path)

                try:
                    candidates.append(ydl.prepare_filename(info))
                except Exception:
                    pass

                candidates.extend(glob.glob(
                    os.path.join(temp_dir, "news_video.*")
                ))

                for path in candidates:
                    if not path or not os.path.isfile(path):
                        continue

                    size = os.path.getsize(path)

                    if size <= 0 or size > max_bytes:
                        log.warning("Extracted video is empty or too large.")
                        continue

                    with open(path, "rb") as file:
                        content = file.read(max_bytes + 1)

                    if len(content) <= max_bytes:
                        log.info("Video extraction completed.")
                        return content

            return None

        except Exception as error:
            log.warning("Video extraction error: %s", error)
            return None
          
