"""화면 상태 준비 단계 실행 (2026-12-10).

설정에 사람이 적은 단계만 순서대로 실행한다(자동 탐색·임의 클릭 없음).
- click 전 대상의 글자·aria-label·value·title에 차단 단어(결제·삭제·로그아웃 등)가 있으면 누르지 않고 멈춘다.
  read_only=false이고 그 단계에 allow_state_change=true일 때만 예외.
- 대상은 정확히 1개여야 한다(여러 개면 엉뚱한 것을 누를 수 있어 실패 처리).
- fill 값은 기록에 남기지 않는다(길이만). 비밀값은 value_env(환경변수 이름)로.
- 단계가 하나라도 실패하면 그 화면은 판정하지 않는다(다른 상태 화면을 검사하는 오판 방지).
"""

import os
from urllib.parse import urljoin

from autouiqa.collect.safety import blocked_action, host_allowed, mask_sensitive
from autouiqa.config import ProjectConfig, Step
from autouiqa.models import StepLog

STEP_TIMEOUT_MS = 10_000


class StepError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status  # FAILED(준비 실패) / BLOCKED(안전 규칙으로 멈춤)


def _target_desc(step: Step) -> str:
    if step.selector:
        return f"selector={step.selector}"
    if step.text:
        return f"text={step.text}"
    if step.testid:
        return f"testid={step.testid}"
    if step.role:
        return f"role={step.role}" + (f" name={step.name}" if step.name else "")
    return step.url or step.key or ""


def _locator(page, step: Step):
    if step.selector:
        return page.locator(step.selector)
    if step.text:
        return page.get_by_text(step.text, exact=True)
    if step.testid:
        return page.get_by_test_id(step.testid)
    return page.get_by_role(step.role, name=step.name, exact=True) if step.name else page.get_by_role(step.role)


def _single(page, step: Step):
    loc = _locator(page, step)
    try:
        loc.first.wait_for(state="attached", timeout=STEP_TIMEOUT_MS)
    except Exception:
        raise StepError("FAILED", f"대상을 찾지 못함: {_target_desc(step)}")
    n = loc.count()
    if n != 1:
        raise StepError("FAILED", f"대상이 {n}개 — 정확히 1개여야 함: {_target_desc(step)}")
    return loc


def _label_of(loc) -> str:
    return loc.evaluate("""el => [el.innerText, el.getAttribute('aria-label'), el.getAttribute('title'),
        el.tagName === 'INPUT' ? el.value : null].filter(Boolean).join(' ')""") or ""


def _value(step: Step) -> str:
    if step.value_env:
        v = os.environ.get(step.value_env)
        if v is None:
            raise StepError("BLOCKED", f"환경변수 {step.value_env}가 없음")
        return v
    return step.value or ""


def run_steps(page, steps: list[Step], config: ProjectConfig, base_url: str) -> list[StepLog]:
    logs: list[StepLog] = []
    for i, step in enumerate(steps, 1):
        log = StepLog(index=i, action=step.action, target=_target_desc(step), status="OK")
        logs.append(log)
        try:
            _run_one(page, step, config, base_url, log)
        except StepError as e:
            log.status, log.detail = e.status, mask_sensitive(str(e))
            e.logs = logs
            raise
        except Exception as e:  # Playwright 시간 초과 등
            log.status = "FAILED"
            log.detail = mask_sensitive(f"{type(e).__name__}: {str(e).splitlines()[0][:200]}")
            err = StepError("FAILED", log.detail)
            err.logs = logs
            raise err from e
    return logs


def _run_one(page, step: Step, config: ProjectConfig, base_url: str, log: StepLog):
    a = step.action
    if a == "goto":
        url = urljoin(base_url + "/", step.url.lstrip("/")) if "://" not in step.url else step.url
        if not host_allowed(url, config.safety.allowed_domains):
            raise StepError("BLOCKED", f"허용 도메인 밖: {url}")
        page.goto(url, wait_until="load", timeout=30_000)
    elif a == "reload":
        page.reload(wait_until="load")
    elif a == "wait":
        page.wait_for_timeout(step.ms)
    elif a == "press":
        page.keyboard.press(step.key)
    elif a == "local_storage":
        page.evaluate("items => { for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v); }",
                      step.items)
        log.detail = f"키 {len(step.items)}개 설정: {', '.join(step.items)}"
    elif a == "wait_for":
        _locator(page, step).first.wait_for(state="visible", timeout=STEP_TIMEOUT_MS)
    else:
        loc = _single(page, step)
        if a == "click":
            label = _label_of(loc)
            word = blocked_action(label, config.safety.blocked_action_words)
            if word and not (step.allow_state_change and not config.safety.read_only):
                raise StepError("BLOCKED", f"상태 변경 동작으로 보여 누르지 않음('{word}'): {label[:60]}")
            log.detail = f"누름: {label[:60]}" + (f" (허용된 상태 변경 '{word}')" if word else "")
            loc.click(timeout=STEP_TIMEOUT_MS)
        elif a == "fill":
            v = _value(step)
            loc.fill(v, timeout=STEP_TIMEOUT_MS)
            log.detail = f"입력 {len(v)}자" + (" (환경변수)" if step.value_env else "")  # 값 자체는 남기지 않음
        elif a == "select":
            loc.select_option(_value(step), timeout=STEP_TIMEOUT_MS)
        elif a == "check":
            loc.check(timeout=STEP_TIMEOUT_MS)
        elif a == "uncheck":
            loc.uncheck(timeout=STEP_TIMEOUT_MS)
    try:
        page.wait_for_load_state("networkidle", timeout=3_000)
    except Exception:
        pass

