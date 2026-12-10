"""수집 중 안전장치 (Phase 1-2, 2026-12-10).

- 허용 도메인 밖 요청은 브라우저 단에서 막고 기록한다(광고·추적·실서비스 API를 실수로 부르지 않게).
- 콘솔·네트워크 로그에 섞여 나오는 이메일·토큰·전화번호를 저장 전에 가린다.
- 클릭 대상 텍스트에 결제·삭제 등 상태 변경 단어가 있으면 막는다(시나리오 실행 시 사용, Phase 1-2 이후).
"""

import re
from urllib.parse import urlparse

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_BEARER = re.compile(r"(?i)\b(bearer|token|access_token|api[_-]?key|authorization|password|passwd|secret)"
                     r"(\s*[:=]\s*|\s+)((?:bearer\s+|basic\s+)?[^\s&\"',;]+)")
_QUERY_SECRET = re.compile(r"(?i)([?&](?:token|access_token|api[_-]?key|key|password|sig|signature|auth)=)[^&#\s]+")
_PHONE = re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b")
_LONG_HEX = re.compile(r"\b[A-Fa-f0-9]{32,}\b")


def mask_sensitive(text: str | None) -> str | None:
    if not text:
        return text
    text = _QUERY_SECRET.sub(r"\1***", text)
    text = _BEARER.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _EMAIL.sub("***@***", text)
    text = _PHONE.sub("***-****-****", text)
    text = _LONG_HEX.sub("***", text)
    return text


def host_allowed(url: str, allowed_domains: list[str]) -> bool:
    """http(s)는 허용 도메인(하위 도메인 포함)만. data:/blob:/about: 같은 페이지 내부 스킴은 허용."""
    parsed = urlparse(url)
    if parsed.scheme in ("data", "blob", "about"):
        return True
    if parsed.scheme not in ("http", "https", "ws", "wss"):
        return False
    host = (parsed.hostname or "").lower()
    for d in allowed_domains:
        d = d.lower().removeprefix("*.")
        if host == d or host.endswith("." + d):
            return True
    return False


def blocked_action(label: str | None, blocked_words: list[str]) -> str | None:
    """클릭하려는 요소의 텍스트·이름에 차단 단어가 있으면 그 단어를 돌려준다."""
    if not label:
        return None
    low = label.lower()
    for w in blocked_words:
        if w.lower() in low:
            return w
    return None
