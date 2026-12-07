import os
import time
from helpers import setup_logger

logger = setup_logger(__name__)

try:
    import yt_dlp
    from yt_dlp.utils import DownloadError
except ImportError:  # pragma: no cover - exercised in unit tests without yt-dlp
    yt_dlp = None

    class DownloadError(Exception):
        """Raised when a video cannot be downloaded."""

logger = setup_logger(__name__)

INSTAGRAM_HOSTS = ("instagram.com", "www.instagram.com")

# Transient extractor/network flakes worth retrying. YouTube's bot-check is not
# in this list — cookies are required, extra attempts will not help.
_RETRYABLE_FRAGMENTS = (
    "universal data for rehydration",
    "unexpected response from webpage",
    "unable to extract challenge data",
    "unable to download webpage",
    "http error 429",
    "too many requests",
    "the page didn't exist",
)

_TIKTOK_HOSTS = ("tiktok.com", "www.tiktok.com")


def _is_instagram_url(url: str) -> bool:
    """Return True if the URL points to Instagram."""
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        return host in INSTAGRAM_HOSTS or host.endswith(".instagram.com")
    except Exception:
        return "instagram.com" in (url or "").lower()


def _is_tiktok_url(url: str) -> bool:
    """Return True if the URL points to TikTok."""
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        return host in _TIKTOK_HOSTS or host.endswith(".tiktok.com")
    except Exception:
        return "tiktok.com" in (url or "").lower()


def _is_youtube_bot_check(exc: Exception) -> bool:
    lower = str(exc).lower()
    return "sign in to confirm" in lower or "not a bot" in lower


def _is_retryable(exc: Exception) -> bool:
    """Return True if a DownloadError is a transient failure worth retrying."""
    if _is_youtube_bot_check(exc):
        return False
    msg = str(exc).lower()
    if "429" in msg:
        return True
    return any(fragment in msg for fragment in _RETRYABLE_FRAGMENTS)


def format_download_error(exc: Exception, url: str) -> str:
    """Turn yt-dlp errors into actionable messages for the UI."""
    message = str(exc)
    lower = message.lower()

    if _is_instagram_url(url):
        if "empty media response" in lower or "not granting access" in lower:
            return (
                "Instagram blocked the download. Public reels need browser impersonation "
                "(curl-cffi); private or age-restricted posts also need cookies. "
                "Update to the latest Pick-a-Recipe image, then in Settings upload a "
                "cookies.txt exported while logged into instagram.com. "
                "Then retry from Tasks or the job page."
            )
        if "impersonation" in lower and "no impersonate target" in lower:
            return (
                "Instagram downloads require the curl-cffi dependency. "
                "Update Pick-a-Recipe or reinstall with: pip install \"yt-dlp[curl-cffi]\""
            )

    if _is_youtube_bot_check(exc):
        return (
            "YouTube blocked the download. Upload a cookies.txt file in Settings "
            "(exported while logged into YouTube), then retry from Tasks or the job page."
        )

    if "cookies" in lower and ("login" in lower or "authentication" in lower):
        return (
            "This video requires authentication. Upload a cookies.txt file in Settings "
            "for the relevant site, then retry from Tasks or the job page."
        )

    return message


class VideoDownloader:
    """Downloads and extracts metadata from videos using yt-dlp.

    Supports multiple video sources including TikTok, YouTube, Instagram, and others
    supported by yt-dlp.
    """

    _MAX_RETRIES = 3
    _RETRY_DELAY = 2  # seconds between attempts

    def __init__(self, url):
        self.url = url
        self.video_id = None
        logger.debug(f"VideoDownloader initialized with URL: {url}")

    def _pin_source_url(self):
        """Reject private/non-http video URLs. CDN hops stay yt-dlp's job."""
        from url_safety import UnsafeURLError, pin_public_http_url

        try:
            pin_public_http_url(self.url)
        except UnsafeURLError as exc:
            raise DownloadError(
                f"This video URL is not safe to fetch: {exc}"
            ) from exc

    def _get_cookie_options(self):
        """Get yt-dlp cookie options from configuration.

        Returns a dict with the uploaded Netscape-format cookies.txt file if
        one is configured, empty dict otherwise.
        """
        from config import config
        config.reload()  # Ensure we have latest config

        cookie_opts = {}

        cookies_file = config.YT_DLP_COOKIES_FILE
        if cookies_file and os.path.exists(cookies_file):
            cookie_opts['cookiefile'] = cookies_file
            logger.debug(f"Using cookies file: {cookies_file}")

        return cookie_opts

    def _base_ydl_opts(self):
        """Shared yt-dlp options for info extraction and download."""
        return {
            "quiet": True,
            "no_warnings": True,
            "remote_components": ["ejs:github"],
            **self._get_cookie_options(),
        }

    def _require_ydl(self):
        if yt_dlp is None:
            raise DownloadError("yt-dlp is not installed")
        return yt_dlp

    def _run_with_retries(self, operation, *, action: str):
        last_exc = None
        for attempt in range(1, self._MAX_RETRIES + 1):
            try:
                return operation()
            except DownloadError as exc:
                last_exc = exc
                if _is_retryable(exc) and attempt < self._MAX_RETRIES:
                    logger.warning(
                        f"{action} attempt {attempt}/{self._MAX_RETRIES} failed "
                        f"({exc}); retrying in {self._RETRY_DELAY}s…"
                    )
                    time.sleep(self._RETRY_DELAY)
                    continue
                raise DownloadError(format_download_error(exc, self.url)) from exc
        raise DownloadError(format_download_error(last_exc, self.url)) from last_exc

    def _get_info(self, with_comments: bool = False):
        """Fetch metadata (description, title, etc.) without downloading the video.

        ``with_comments`` also asks yt-dlp for comments (see creator_comments).
        They are a bonus: when fetching them fails, the info is fetched again
        without them.
        """
        logger.debug(f"Fetching video info for: {self.url}")
        self._pin_source_url()
        ydl_opts = {
            **self._base_ydl_opts(),
            "skip_download": True,
        }

        def _extract(opts):
            ydl_mod = self._require_ydl()
            with ydl_mod.YoutubeDL(opts) as ydl:
                return ydl.extract_info(self.url, download=False)

        info = None
        if with_comments and _comments_supported(self.url):
            try:
                info = self._run_with_retries(
                    lambda: _extract({**ydl_opts, **_COMMENT_OPTS}), action="Info extract")
            except DownloadError as exc:
                logger.info(f"Comments unavailable, fetching info without them: {exc}")
        if info is None:
            info = self._run_with_retries(lambda: _extract(ydl_opts), action="Info extract")
        self.video_id = info.get("id")
        logger.debug(f"Video ID extracted: {self.video_id}")
        return info

    def _download_video(self):
        """Download the video to /tmp/<video_id>/ folder."""
        dish_dir = os.path.join("/tmp", self.video_id)
        video_path = os.path.join(dish_dir, f"{self.video_id}.mp4")
        os.makedirs(dish_dir, exist_ok=True)
        logger.debug(f"Downloading video to: {video_path}")
        if os.path.exists(video_path):
            logger.info("Video already downloaded.")
        else:
            logger.debug(f"Starting download from: {self.url}")
            self._pin_source_url()
            ydl_opts = {
                **self._base_ydl_opts(),
                "outtmpl": video_path,
                # Prefer a single merged file with audio; fall back to mux or best available.
                "format": "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
                "merge_output_format": "mp4",
            }

            def _download():
                ydl_mod = self._require_ydl()
                with ydl_mod.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([self.url])

            self._run_with_retries(_download, action="Download")
            logger.debug(f"Download completed: {video_path}")
        return self.video_id, video_path


_CREATOR_NAME_MAX = 100
_CREATOR_URL_MAX = 500


def _clean_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = "".join(ch for ch in value if ch.isprintable())
    return " ".join(text.split())[:limit]


# Top comments only, and few: the creator's pinned comment sits near the top.
# YouTube would otherwise page through every comment.
_COMMENT_OPTS = {
    "getcomments": True,
    "extractor_args": {"youtube": {"max_comments": ["30", "30", "0"],
                                   "comment_sort": ["top"]}},
}
_COMMENTS_MAX = 3
# Room for two full versions of a recipe: creators often pin one in grams and one in cups.
_COMMENTS_CHARS_MAX = 4000


# Only these sites get comments: others (SoundCloud, Bilibili, embeds reached
# through the generic extractor) page through every comment with no cap.
_COMMENT_HOSTS = ("youtube.com", "youtu.be", "instagram.com")


def _comments_supported(url) -> bool:
    """True when the URL's host is one of _COMMENT_HOSTS or a subdomain of one."""
    from urllib.parse import urlparse

    try:
        host = (urlparse(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in _COMMENT_HOSTS)


def _handle(value) -> str:
    return str(value).strip().lstrip("@").lower() if value else ""


def creator_comments(info: dict | None) -> list[str]:
    """The creator's own comments under the video, pinned ones first.

    Creators often put the written recipe in a pinned comment. Only comments
    by the uploader are kept (YouTube's ``author_is_uploader``, or the
    author's id or handle matching the uploader's, which is how Instagram can
    be read), plus YouTube's pinned comment. Ids are compared only with ids
    and handles only with handles: display names (``uploader``, YouTube's
    ``channel``) never count, since any commenter can pick a handle equal to
    the creator's display name. Replies and comments repeating
    the description are dropped. Line breaks survive: ingredient lists need
    them. At most _COMMENTS_MAX comments and _COMMENTS_CHARS_MAX characters.
    """
    if not isinstance(info, dict) or not isinstance(info.get("comments"), list):
        return []
    creator_ids = {_handle(info.get(k)) for k in ("uploader_id", "channel_id")} - {""}
    # Handles: a non-numeric uploader_id (YouTube's @handle, sometimes
    # Instagram's username), and Instagram's channel, which is the username.
    creator_handles = {h for h in (_handle(info.get("uploader_id")),) if h and not h.isdigit()}
    if str(info.get("extractor_key") or "").startswith("Instagram"):
        creator_handles.add(_handle(info.get("channel")))
    creator_handles.discard("")
    description = " ".join(str(info.get("description") or "").split())
    picked: list[tuple[bool, str]] = []
    for comment in info["comments"]:
        if not isinstance(comment, dict) or comment.get("parent", "root") != "root":
            continue
        author_id = _handle(comment.get("author_id"))
        author = _handle(comment.get("author"))
        by_creator = ((author_id and author_id in creator_ids)
                      or (author and author in creator_handles))
        pinned = bool(comment.get("is_pinned"))
        if not (pinned or comment.get("author_is_uploader") or by_creator):
            continue
        raw = comment.get("text")
        if not isinstance(raw, str):
            continue
        lines = (" ".join("".join(ch for ch in line if ch.isprintable()).split())
                 for line in raw.splitlines())
        text = "\n".join(line for line in lines if line)
        if text and " ".join(text.split()) != description:
            picked.append((pinned, text))
    picked.sort(key=lambda item: not item[0])  # stable: pinned first, else site order
    out: list[str] = []
    budget = _COMMENTS_CHARS_MAX
    for _, text in picked[:_COMMENTS_MAX]:
        if budget <= 0:
            break
        out.append(text[:budget])
        budget -= len(out[-1])
    return out


def _clean_http_url(value) -> str:
    """An absolute http(s) URL with a host, or ''. Never javascript: or data:."""
    from urllib.parse import urlparse

    text = _clean_text(value, _CREATOR_URL_MAX)
    if not text:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return text


def creator_from_info(info: dict | None) -> dict | None:
    """Who made the video, from yt-dlp's info dict.

    Returns {"name", "url", "upload_date"} with "" for what the site did not
    report, or None when there is no creator name. The name is the @handle
    when the site has one (YouTube uploader_id, or the last path segment of a
    TikTok/YouTube profile URL), else the display name.
    """
    if not isinstance(info, dict):
        return None
    url = _clean_http_url(info.get("uploader_url")) or _clean_http_url(info.get("channel_url"))
    handle = _clean_text(info.get("uploader_id"), _CREATOR_NAME_MAX)
    if not handle.startswith("@"):
        handle = ""
        if url:
            last = url.rstrip("/").rsplit("/", 1)[-1]
            if last.startswith("@") and len(last) > 1:
                handle = _clean_text(last, _CREATOR_NAME_MAX)
    name = handle or next(
        (n for n in (_clean_text(info.get(k), _CREATOR_NAME_MAX)
                     for k in ("uploader", "channel", "creator")) if n),
        "",
    )
    if not name:
        return None
    raw_date = str(info.get("upload_date") or "")
    upload_date = ""
    if len(raw_date) == 8 and raw_date.isdigit():
        upload_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    return {"name": name, "url": url, "upload_date": upload_date}


def apply_creator(recipe_data: dict, creator: dict | None) -> dict:
    """Record the video's creator on a Schema.org recipe, in place.

    The creator goes in ``author`` (a Person) and the upload date in
    ``video.uploadDate``; ``datePublished`` stays the import date.
    """
    if not creator or not isinstance(recipe_data, dict):
        return recipe_data
    author = {"@type": "Person", "name": creator["name"]}
    if creator.get("url"):
        author["url"] = creator["url"]
    recipe_data["author"] = author
    if creator.get("upload_date"):
        video = recipe_data.get("video")
        if not isinstance(video, dict):
            video = {"@type": "VideoObject", "url": recipe_data.get("url") or ""}
            recipe_data["video"] = video
        video["uploadDate"] = creator["upload_date"]
    return recipe_data
