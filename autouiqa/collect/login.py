"""로그인 세션 저장 (2026-12-10): 사람이 브라우저 창에서 직접 로그인 → Enter → Playwright storage_state 파일로 저장.

- 아이디·비밀번호를 도구가 받거나 입력하지 않는다(사람이 창에서 직접). AI가 누르는 것도 없음.
- 로그인 중에는 사람이 조작하므로 도메인·POST 차단을 걸지 않는다(SSO 이동 등). 수집(collect)은 기존 안전 규칙 그대로.
- 저장 파일에는 세션 쿠키가 들어 있음 → git 무시 대상인지 확인하고 아니면 저장 거부. 값은 화면·로그에 안 찍음.
"""

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from autouiqa.config import ProjectConfig


class LoginError(Exception):
    pass


def _git_ignored(path: Path) -> bool | None:
    """git 저장소 안이면 무시 대상인지, 저장소 밖이면 None."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path.parent, capture_output=True, text=True)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if top.returncode != 0:
        return None
    r = subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=path.parent)
    return r.returncode == 0


def save_login(config: ProjectConfig, *, url: str | None = None, browser: str = "chromium", overwrite: bool = False,
               headless: bool = False, wait: Callable[[], None] = lambda: input()) -> dict:
    if not config.auth or not config.auth.storage_state:
        raise LoginError("설정에 auth.storage_state(저장할 파일 경로)가 없습니다")
    out = config.auth.storage_state
    if out.exists() and not overwrite:
        raise LoginError(f"이미 있습니다: {out} (--overwrite로 교체)")
    out.parent.mkdir(parents=True, exist_ok=True)
    if _git_ignored(out) is False:
        raise LoginError(f"{out.name}이(가) git 무시 대상이 아닙니다 — 세션 쿠키가 커밋될 수 있어 저장하지 않음. "
                         ".gitignore에 추가하세요(예: **/storage_state*.json)")
    from playwright.sync_api import sync_playwright
    from urllib.parse import urlparse
    if url and urlparse(url).scheme:
        target = url
    else:
        target = config.base_url + ("/" + url.lstrip("/") if url else "")
    with sync_playwright() as p:
        b = getattr(p, browser).launch(headless=headless)
        try:
            ctx = b.new_context()
            page = ctx.new_page()
            page.goto(target)
            print(f"브라우저 창에서 직접 로그인한 뒤, 여기서 Enter를 누르세요. (대상: {target})")
            wait()
            ctx.storage_state(path=str(out))
            cookies = ctx.cookies()
        finally:
            b.close()
    exp = [c["expires"] for c in cookies if c.get("expires", -1) > 0]
    earliest = datetime.fromtimestamp(min(exp), tz=timezone.utc).astimezone().isoformat(timespec="minutes") if exp else None
    return {"path": str(out), "cookies": len(cookies), "earliest_expiry": earliest,
            "domains": sorted({c["domain"].lstrip(".") for c in cookies})}
