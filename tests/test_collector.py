import pytest

from app.collector import check_url_safe
from app.errors import InvalidUrl, UnsafeUrl


@pytest.mark.parametrize("url", [
    "http://localhost/admin",
    "http://127.0.0.1:8000",
    "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.5",
    "http://192.168.1.1",
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",
])
def test_private_addresses_blocked(url):
    with pytest.raises(UnsafeUrl):
        check_url_safe(url)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com", "javascript:alert(1)", "not a url", "",
    "http://user:pass@example.com", "http://example.com:99999",
])
def test_invalid_urls_rejected(url):
    with pytest.raises(InvalidUrl):
        check_url_safe(url)


def test_public_ip_allowed():
    assert check_url_safe("https://8.8.8.8/") == "https://8.8.8.8/"
