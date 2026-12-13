import pytest

from app.redact import StreamRestorer, redact, restore
from app.router import decide_route


def test_redacts_common_identifiers_and_restores():
    text = ("Mail ali.khan@example.com or call +92 300 1234567. CNIC 34101-1234567-1. "
            "Card 4111 1111 1111 1111. Date 2026-12-10 stays.")
    clean, mapping = redact(text)
    assert "ali.khan@example.com" not in clean and "1234567" not in clean.replace("[", "")
    assert "4111" not in clean and "2026-12-10" in clean
    assert restore(clean, mapping) == text


def test_same_value_same_placeholder():
    clean, mapping = redact("a@b.com and again a@b.com")
    assert clean.count("[EMAIL_1]") == 2 and len(mapping) == 1


def test_stream_restorer_handles_split_placeholders():
    r = StreamRestorer({"[EMAIL_1]": "a@b.com"})
    out = "".join(r.feed(t) for t in ["Write to ", "[EMA", "IL_1", "] now ", "[unclosed"]) + r.flush()
    assert out == "Write to a@b.com now [unclosed"


@pytest.mark.parametrize("kwargs, route, level, approval", [
    (dict(text="solar power", source_kind="public_web"), "local", "public", False),
    (dict(text="solar power", source_kind="public_web", allow_cloud=True), "cloud", "public", False),
    (dict(text="anything", source_kind="upload"), "local", "sensitive", False),
    (dict(text="anything", source_kind="upload", user_opted_in_cloud=True), "cloud", "sensitive", True),
    (dict(text="anything", source_kind="upload", user_opted_in_cloud=True, offline=True),
     "local", "sensitive", False),
    (dict(text="solar", source_kind="public_web", allow_cloud=True, offline=True),
     "local", "public", False),
    (dict(text="my email is a@b.com", source_kind="user_input"), "local", "sensitive", False),
    (dict(text="patient diagnosis summary", source_kind="user_input"), "local", "sensitive", False),
])
def test_router_policy(kwargs, route, level, approval):
    d = decide_route(**kwargs)
    assert (d.route, d.level, d.needs_approval) == (route, level, approval)
    assert d.reason


def test_sensitive_cloud_requires_redaction():
    d = decide_route("x", source_kind="upload", user_opted_in_cloud=True)
    assert d.needs_redaction and d.needs_approval
