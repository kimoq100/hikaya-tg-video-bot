"""Photo/video -> Telegram sticker (WEBP) conversion with ffmpeg.

Telegram sticker limits: static WEBP must be 512px on one side and <=512 KB,
animated WEBP 512x512, <=3 s and <=500 KB.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path

SIZE = 512
MAX_STATIC_BYTES = 512 * 1024
MAX_ANIMATED_BYTES = 500 * 1024
ANIM_SECONDS = 3
ANIM_FPS = 15


class StickerError(Exception):
    """User-facing sticker failure."""


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def _scale_pad() -> str:
    return (
        f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=decrease,"
        f"pad={SIZE}:{SIZE}:(ow-iw)/2:(oh-ih)/2:color=0x00000000"
    )


def _ffmpeg(args: list[str], timeout: int = 120) -> None:
    if not ffmpeg_available():
        raise StickerError("ffmpeg مش متاح على السيرفر.")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *args]
    try:
        subprocess.run(cmd, check=True, timeout=timeout,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.TimeoutExpired as exc:
        raise StickerError("التحويل خد وقت طويل.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode("utf-8", "ignore")[:300]
        raise StickerError(f"مش قادر أحوّل الملف لملصق. {detail}".strip()) from exc


def make_static(src: Path, out: Path) -> Path:
    """One image -> static WEBP sticker, shrinking quality until it fits."""
    for q in (80, 60, 40, 25):
        _ffmpeg(["-i", str(src), "-vf", _scale_pad(),
                 "-c:v", "libwebp", "-lossless", "0", "-q:v", str(q),
                 "-frames:v", "1", str(out)])
        if out.exists() and out.stat().st_size <= MAX_STATIC_BYTES:
            return out
    raise StickerError("الملصق طلع أكبر من الحد المسموح.")


def make_animated(src: Path, out: Path) -> Path:
    """Short clip -> animated WEBP sticker (max 3 s, 15 fps)."""
    for q in (60, 40, 25, 15):
        _ffmpeg(["-t", str(ANIM_SECONDS), "-i", str(src), "-an",
                 "-vf", f"fps={ANIM_FPS}," + _scale_pad(),
                 "-c:v", "libwebp", "-lossless", "0", "-q:v", str(q),
                 "-loop", "0", "-vsync", "0", str(out)])
        if out.exists() and out.stat().st_size <= MAX_ANIMATED_BYTES:
            return out
    raise StickerError("الملصق المتحرك طلع أكبر من الحد المسموح.")


async def make_sticker(src: Path, animated: bool) -> Path:
    """Run the conversion off the event loop and return the WEBP path."""
    out = Path(tempfile.mkdtemp(prefix="sticker-")) / "sticker.webp"
    loop = asyncio.get_running_loop()
    maker = make_animated if animated else make_static
    return await loop.run_in_executor(None, maker, Path(src), out)
