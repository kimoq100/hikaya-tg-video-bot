"""تحميل الفيديوهات من تيك توك وإنستجرام وفيسبوك بـ yt-dlp.

يوتيوب مرفوض بقرار من كريم. الملف بيتبعت كـ document عشان يفضل بجودته.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from bot import db, menus

log = logging.getLogger("bot.downloads")

# تيليجرام بيرفض أي ملف أكبر من 50 ميجا من البوت.
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

TIKTOK_DOMAINS = ("tiktok.com", "tiktokv.com")
INSTAGRAM_DOMAINS = ("instagram.com", "instagr.am")
FACEBOOK_DOMAINS = ("facebook.com", "fb.watch", "fb.com")
YOUTUBE_DOMAINS = ("youtube.com", "youtu.be", "youtube-nocookie.com")

# yt-dlp معندهوش extractor لروابط fb.watch أو facebook.com/share/... فلازم نتبعها الأول.
FACEBOOK_SHORT_HOSTS = ("fb.watch",)


class TooBig(Exception):
    """الفيديو أكبر من حد تيليجرام."""


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _in(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify(text: str, pattern) -> tuple[str | None, str | None]:
    """يرجّع (النوع, اللينك) لأول لينك تيك توك أو إنستجرام أو فيسبوك أو يوتيوب."""
    for match in pattern.findall(text or ""):
        host = _host(match)
        if _in(host, TIKTOK_DOMAINS):
            return "tiktok", match
        if _in(host, INSTAGRAM_DOMAINS):
            return "instagram", match
        if _in(host, FACEBOOK_DOMAINS):
            return "facebook", match
        if _in(host, YOUTUBE_DOMAINS):
            return "youtube", match
    return None, None


def _resolve_facebook(url: str) -> str:
    """يتبع fb.watch / facebook.com/share/... لحد لينك الفيديو الحقيقي."""
    import urllib.request

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.geturl() or url
    except Exception:
        return url


def _prepare_url(url: str) -> str:
    host = _host(url)
    if _in(host, FACEBOOK_SHORT_HOSTS) or "/share/" in urlparse(url).path:
        return _resolve_facebook(url)
    return url


def max_bytes() -> int:
    mb = db.get_int("downloads.max_mb", 50)
    return min(mb, 50) * 1024 * 1024 if mb else MAX_UPLOAD_BYTES


def _download(url: str, outdir: Path) -> Path:
    """ينزّل فيديو واحد في outdir بـ yt-dlp. Blocking: بيشتغل في thread."""
    import yt_dlp

    url = _prepare_url(url)
    limit = max_bytes()
    opts = {
        "outtmpl": str(outdir / "%(id).40s.%(ext)s"),
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "restrictfilenames": True,
        "retries": 2,
        "socket_timeout": 30,
        "max_filesize": limit,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True) or {}

    for item in info.get("requested_downloads") or []:
        path = item.get("filepath")
        if path and Path(path).is_file():
            return Path(path)

    files = [
        p for p in outdir.iterdir()
        if p.is_file() and p.suffix not in {".part", ".ytdl", ".json"}
    ]
    if files:
        return max(files, key=lambda p: p.stat().st_size)

    size = info.get("filesize") or info.get("filesize_approx") or 0
    if size and size > limit:
        raise TooBig(str(size))
    raise RuntimeError("yt-dlp produced no file")


async def _send_video(message, path: Path) -> None:
    if path.stat().st_size > max_bytes():
        await message.reply_text(menus.TOO_BIG_AR)
        return
    with path.open("rb") as fh:
        await message.reply_document(
            document=fh,
            filename=path.name,
            caption="تم ✅",
            supports_streaming=True,
            read_timeout=120,
            write_timeout=600,
        )


async def _safe_edit(message, text: str) -> None:
    try:
        await message.edit_text(text)
    except Exception:  # الرسالة ممكن تكون اتمسحت أو مفيش تغيير
        pass


async def handle_link(message, url: str) -> None:
    """ينزّل اللينك ويبعت الفيديو، وبيوضح السبب لو فشل."""
    status = await message.reply_text(menus.DOWNLOADING_AR)
    loop = asyncio.get_running_loop()
    try:
        with tempfile.TemporaryDirectory(prefix="kimo-") as tmp:
            path = await loop.run_in_executor(None, _download, url, Path(tmp))
            await _send_video(message, path)
    except TooBig:
        await _safe_edit(status, menus.TOO_BIG_AR)
    except Exception as exc:
        log.warning("download failed: %s: %s", type(exc).__name__, str(exc)[:300])
        await _safe_edit(status, menus.FAIL_AR)
    else:
        try:
            await status.delete()
        except Exception:
            pass
