"""수집 안전장치 (Phase 1-2). 브라우저·네트워크 없음."""

from autouiqa.collect.safety import blocked_action, host_allowed, mask_sensitive
from autouiqa.config import DEFAULT_BLOCKED_ACTION_WORDS


def test_mask_sensitive_values():
    s = mask_sensitive("결제 실패 token=abc123 user@example.com 010-1234-5678 https://x.io/a?api_key=XYZ&page=2")
    assert "abc123" not in s and "user@example.com" not in s and "1234-5678" not in s and "XYZ" not in s
    assert "page=2" in s and "결제 실패" in s
    assert mask_sensitive("Authorization: Bearer eyJhbGciOi") .count("eyJ") == 0
    assert mask_sensitive(None) is None


def test_host_allowed():
    allowed = ["127.0.0.1", "*.example.com"]
    assert host_allowed("http://127.0.0.1:8000/a.png", allowed)
    assert host_allowed("https://img.example.com/x", allowed)
    assert host_allowed("https://example.com/x", allowed)
    assert not host_allowed("https://example.com.evil.net/x", allowed)
    assert not host_allowed("https://tracker.example.net/p.gif", allowed)
    assert host_allowed("data:image/png;base64,AAA", allowed)
    assert not host_allowed("file:///C:/secret.txt", allowed)


def test_blocked_action_words():
    words = DEFAULT_BLOCKED_ACTION_WORDS
    assert blocked_action("결제하기", words) == "결제"
    assert blocked_action("Sign Out", words) == "sign out"
    assert blocked_action("다음", words) is None
    assert blocked_action(None, words) is None
