"""Offline tests: URL validation, size formatting, format selection, size caps."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from bot import downloader


def test_first_url_finds_link_inside_text():
    text = "بص الفيديو ده https://www.tiktok.com/@x/video/123؟ حلو"
    assert downloader.first_url(text) == "https://www.tiktok.com/@x/video/123"


def test_first_url_returns_none_without_link():
    assert downloader.first_url("مفيش لينك هنا") is None


def test_first_url_strips_trailing_punctuation():
    assert downloader.first_url("شوف (https://youtu.be/abc).") == "https://youtu.be/abc"


def test_validate_rejects_non_http_scheme():
    with pytest.raises(downloader.InvalidLink):
        downloader.validate_url("file:///etc/passwd")


def test_validate_rejects_localhost():
    with pytest.raises(downloader.InvalidLink):
        downloader.validate_url("http://127.0.0.1:8080/video")


def test_validate_rejects_credentials_in_url():
    with pytest.raises(downloader.InvalidLink):
        downloader.validate_url("https://user:pass@example.com/x")


def test_validate_accepts_public_link():
    assert downloader.validate_url("https://example.com/video.mp4").startswith("https://")


def test_human_size():
    assert downloader.human_size(999) == "999 B"
    assert downloader.human_size(5 * 1024 * 1024) == "5.0 MB"


def test_format_selector_respects_cap_and_height():
    selector = downloader._format_selector(45 * 1024 * 1024, 480, can_merge=True)
    assert "[height<=480]" in selector
    assert f"[filesize<{45 * 1024 * 1024}]" in selector
    # always ends with a plain fallback so unknown-size sites still work
    assert selector.split("/")[-1] == "b"


def test_format_selector_without_ffmpeg_has_no_merge():
    selector = downloader._format_selector(45 * 1024 * 1024, 720, can_merge=False)
    assert "+ba" not in selector
