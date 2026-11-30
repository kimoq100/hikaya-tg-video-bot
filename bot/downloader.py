"""Core download logic for the Telegram video bot.

Deliberately free of Telegram imports so it can be unit-tested on its own.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

import yt_dlp

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

# Blocks SSRF: the bot must never be tricked into fetching internal addresses.
BLOCKED_SCHEMES = {"file", "ftp", "data", "javascript"}

HEIGHT_TIERS = (720, 480, 360)


class DownloadError(Exception):
    """Base class for expected, user-facing failures."""


class InvalidLink(DownloadError):
    pass


class TooLarge(DownloadError):
    pass


class TooLong(DownloadError):
    pass


@dataclass
class DownloadResult:
    path: Path
    title: str
    webpage_url: str
    duration: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    is_video: bool = True
    compressed: bool = False
    workdir: Optional[Path] = field(default=None, repr=False)

    @property
    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def cleanup(self) -> None:
        if self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)


def first_url(text: str) -> Optional[str]:
    """Return the first http(s) URL found in a message, or None."""
    if not text:
        return None
    match = URL_RE.search(text)
    return match.group(0).rstrip(").,،؛!؟") if match else None


def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False
    return True


def validate_url(raw: str) -> str:
    """Reject anything that is not a public http(s) link."""
    url = (raw or "").strip()
    if len(url) > 2048:
        raise InvalidLink("اللينك طويل أوي")
    parsed = urlparse(url)
    if parsed.scheme.lower() in BLOCKED_SCHEMES or parsed.scheme.lower() not in {"http", "https"}:
        raise InvalidLink("لازم اللينك يبدأ بـ http أو https")
    if not parsed.hostname:
        raise InvalidLink("اللينك مش مفهوم")
    if parsed.username or parsed.password:
        raise InvalidLink("اللينك فيه بيانات دخول، مش هينفع")
    if not _is_public_host(parsed.hostname):
        raise InvalidLink("اللينك ده مش لينك عام على الإنترنت")
    return url


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _format_selector(max_bytes: int, height: int, can_merge: bool) -> str:
    """Prefer a single mp4 under the size cap, then progressively looser picks."""
    cap = int(max_bytes)
    parts = []
    if can_merge:
        parts += [
            f"bv*[height<={height}][filesize<{cap}][ext=mp4]+ba[ext=m4a]/b[height<={height}][filesize<{cap}][ext=mp4]",
            f"bv*[height<={height}][filesize<{cap}]+ba/b[height<={height}][filesize<{cap}]",
        ]
    parts += [
        f"b[height<={height}][filesize<{cap}][ext=mp4]",
        f"b[height<={height}][filesize<{cap}]",
        f"b[filesize<{cap}]",
        f"b[height<={height}]",
        "b",
    ]
    return "/".join(parts)


def _ydl_opts(
    workdir: Path,
    max_bytes: int,
    height: int,
    progress_hook: Optional[Callable[[dict], None]],
    cookies_file: Optional[str],
) -> dict:
    opts = {
        "outtmpl": os.path.join(str(workdir), "%(id).40s.%(ext)s"),
        "format": _format_selector(max_bytes, height, _ffmpeg_available()),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "restrictfilenames": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 25,
        "concurrent_fragment_downloads": 4,
        "max_filesize": max_bytes,
        "overwrites": True,
        "nocheckcertificate": False,
        "progress_hooks": [progress_hook] if progress_hook else [],
    }
    if cookies_file and Path(cookies_file).is_file():
        opts["cookiefile"] = str(cookies_file)
    return opts


def _compress(src: Path, dst: Path, max_height: int, crf: int) -> bool:
    """Transcode down to fit the upload cap. Returns True when dst exists."""
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vf", f"scale=-2:'min({max_height},ih)'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        str(dst),
    ]
    try:
        subprocess.run(cmd, check=True, timeout=900)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return False
    return dst.is_file() and dst.stat().st_size > 0


def _download_sync(
    url: str,
    workdir: Path,
    max_mb: int,
    max_duration_min: int,
    progress_hook: Optional[Callable[[dict], None]],
    cookies_file: Optional[str],
) -> DownloadResult:
    max_bytes = int(max_mb * 1024 * 1024)

    with yt_dlp.YoutubeDL(
        {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 25,
            "skip_download": True,
        }
    ) as probe:
        info = probe.extract_info(url, download=False)

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise DownloadError("مفيش فيديو في اللينك ده")
        info = entries[0]

    duration = info.get("duration")
    if duration and max_duration_min and duration > max_duration_min * 60:
        raise TooLong(
            f"الفيديو أطول من {max_duration_min} دقيقة. جرّب حاجة أقصر."
        )

    last_error: Optional[Exception] = None
    for height in HEIGHT_TIERS:
        before = {p.name for p in workdir.iterdir()}
        opts = _ydl_opts(workdir, max_bytes, height, progress_hook, cookies_file)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
        except yt_dlp.utils.DownloadError as exc:
            msg = str(exc).lower()
            last_error = exc
            if "max-filesize" in msg or "larger than" in msg or "file is larger" in msg:
                continue
            if "private" in msg or "login" in msg or "cookies" in msg:
                raise DownloadError(
                    "الفيديو ده محتاج تسجيل دخول أو خاص، فمش هقدر أحمّله."
                ) from exc
            if "unsupported url" in msg:
                raise DownloadError("الموقع ده مش مدعوم.") from exc
            raise DownloadError("التحميل فشل. جرّب لينك تاني.") from exc

        new_files = [
            p for p in workdir.iterdir()
            if p.is_file() and p.name not in before and not p.name.endswith(".part")
        ]
        if not new_files:
            continue
        video = max(new_files, key=lambda p: p.stat().st_size)
        if video.stat().st_size <= max_bytes:
            return DownloadResult(
                path=video,
                title=(info.get("title") or "فيديو").strip(),
                webpage_url=info.get("webpage_url") or url,
                duration=int(duration) if duration else None,
                width=info.get("width"),
                height=info.get("height"),
                is_video=_looks_like_video(video),
                workdir=workdir,
            )
        # Too big even at this tier: drop it and try a lower resolution.
        video.unlink(missing_ok=True)

    # Last resort: compress whatever we already have, if any file survived.
    candidates = [p for p in workdir.iterdir() if p.is_file() and not p.name.endswith(".part")]
    if candidates and _ffmpeg_available():
        source = max(candidates, key=lambda p: p.stat().st_size)
        for max_height, crf in ((480, 30), (360, 33), (360, 38)):
            out = workdir / f"compressed_{max_height}_{crf}.mp4"
            if _compress(source, out, max_height, crf) and out.stat().st_size <= max_bytes:
                return DownloadResult(
                    path=out,
                    title=(info.get("title") or "فيديو").strip(),
                    webpage_url=info.get("webpage_url") or url,
                    duration=int(duration) if duration else None,
                    width=info.get("width"),
                    height=max_height,
                    is_video=True,
                    compressed=True,
                    workdir=workdir,
                )

    raise TooLarge(
        f"الفيديو أكبر من {max_mb} ميجا حتى بعد الضغط، وتليجرام بوت مسموح له "
        "يبعت 50 ميجا بس. جرّب فيديو أقصر."
    ) from last_error


def _looks_like_video(path: Path) -> bool:
    return path.suffix.lower() in {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


def _download_audio_sync(
    url: str,
    workdir: Path,
    max_mb: int,
    max_duration_min: int,
    progress_hook: Optional[Callable[[dict], None]],
    cookies_file: Optional[str],
) -> DownloadResult:
    max_bytes = int(max_mb * 1024 * 1024)
    if not _ffmpeg_available():
        raise DownloadError("تحويل الصوت مش متاح دلوقتي.")
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True,
                           "socket_timeout": 25, "skip_download": True}) as probe:
        info = probe.extract_info(url, download=False)
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise DownloadError("مفيش فيديو في اللينك ده")
        info = entries[0]
    duration = info.get("duration")
    if duration and max_duration_min and duration > max_duration_min * 60:
        raise TooLong(f"الفيديو أطول من {max_duration_min} دقيقة. جرّب حاجة أقصر.")
    opts = {
        "outtmpl": os.path.join(str(workdir), "%(id).40s.%(ext)s"),
        "format": "bestaudio/best",
        "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True,
        "restrictfilenames": True, "retries": 3, "socket_timeout": 25,
        "progress_hooks": [progress_hook] if progress_hook else [],
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}],
    }
    if cookies_file and Path(cookies_file).is_file():
        opts["cookiefile"] = str(cookies_file)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc).lower()
        if "private" in msg or "login" in msg or "cookies" in msg:
            raise DownloadError("الفيديو ده محتاج تسجيل دخول أو خاص، فمش هقدر أحمّله.") from exc
        if "unsupported url" in msg:
            raise DownloadError("الموقع ده مش مدعوم.") from exc
        raise DownloadError("التحميل فشل. جرّب لينك تاني.") from exc
    files = [p for p in workdir.iterdir() if p.is_file() and p.suffix.lower() == ".mp3"]
    if not files:
        raise DownloadError("مقدرتش أطلّع الصوت من الفيديو ده.")
    audio = max(files, key=lambda p: p.stat().st_size)
    if audio.stat().st_size > max_bytes:
        raise TooLarge(
            f"الصوت حجمه {human_size(audio.stat().st_size)} وأكبر من الحد المسموح "
            f"({max_mb} ميجا). جرّب مقطع أقصر."
        )
    return DownloadResult(
        path=audio, title=(info.get("title") or "صوت").strip(),
        webpage_url=info.get("webpage_url") or url,
        duration=int(duration) if duration else None, is_video=False, workdir=workdir,
    )


def _probe_sync(url: str) -> dict:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True,
                           "socket_timeout": 25, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise DownloadError("مفيش فيديو في اللينك ده")
        info = entries[0]
    heights = sorted({f.get("height") for f in (info.get("formats") or []) if f.get("height")})
    size = info.get("filesize") or info.get("filesize_approx")
    return {
        "title": (info.get("title") or "").strip(),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "heights": heights,
        "size": size,
        "uploader": info.get("uploader"),
        "description": (info.get("description") or "").strip(),
        "tags": [t for t in (info.get("tags") or []) if isinstance(t, str)][:30],
    }


async def probe(url: str) -> dict:
    """Metadata only (title, duration, thumbnail, real available heights)."""
    url = validate_url(url)
    try:
        return await asyncio.to_thread(_probe_sync, url)
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc).lower()
        if "unsupported url" in msg:
            raise DownloadError("الموقع ده مش مدعوم.") from exc
        if "private" in msg or "login" in msg or "cookies" in msg:
            raise DownloadError("الفيديو ده خاص أو محتاج تسجيل دخول.") from exc
        raise DownloadError("مقدرتش أجيب معلومات اللينك ده.") from exc


async def download(
    url: str,
    *,
    mode: str = "video",
    max_mb: int = 45,
    max_duration_min: int = 20,
    workdir: Optional[Path] = None,
    on_progress: Optional[Callable[[dict], None]] = None,
    cookies_file: Optional[str] = None,
) -> DownloadResult:
    """Download a video for Telegram delivery. Caller must call result.cleanup()."""
    url = validate_url(url)
    workdir = workdir or Path(tempfile.mkdtemp(prefix="tgvid_"))
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        fn = _download_audio_sync if mode == "audio" else _download_sync
        return await asyncio.to_thread(
            fn, url, workdir, max_mb, max_duration_min, on_progress, cookies_file
        )
    except Exception:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
