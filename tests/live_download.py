"""Manual live test: python tests/live_download.py <url> [max_mb]

Downloads one link through the same code path the bot uses and prints the result.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import downloader


async def main() -> None:
    url = sys.argv[1]
    max_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 45
    seen = []
    result = await downloader.download(
        url, max_mb=max_mb, max_duration_min=20, on_progress=lambda d: seen.append(d)
    )
    try:
        print("OK")
        print("title:", result.title)
        print("file:", result.path.name)
        print("size:", downloader.human_size(result.size))
        print("duration:", result.duration, "height:", result.height, "video:", result.is_video,
              "compressed:", result.compressed)
        print("progress events:", len(seen))
    finally:
        result.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
