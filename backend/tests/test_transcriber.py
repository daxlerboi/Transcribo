import pytest
from fastapi import HTTPException

from transcriber import validate_url


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://example.com/video.mp4",
    "http://127.0.0.1/video",
    "http://10.0.0.1/video",
    "http://192.168.1.20/video",
    "http://user:pass@example.com/video",
    "http://example.com:8080/video",
])
def test_rejects_unsafe_urls(url):
    with pytest.raises(HTTPException):
        validate_url(url)


def test_accepts_public_ip_url():
    validate_url("https://8.8.8.8/video.mp4")
