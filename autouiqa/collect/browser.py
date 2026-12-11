"""Playwright 화면 수집기 (Phase 1-2, 2026-12-10).

화면 × 브라우저 × viewport마다: 전체 페이지 스크린샷(원본, 이후 수정 안 함) + DOM 요소 JSON +
콘솔 오류·페이지 오류·네트워크 실패를 runs/<run_id>/ 아래에 저장한다.

- 허용 도메인 밖 요청은 route에서 abort하고 "blocked"로 기록한다.
- 화면 상태는 설정의 steps(선언형 단계)로 준비. 실패·차단되면 그 화면은 판정하지 않는다(FAILED/BLOCKED).
- Python 시나리오 파일(screen.scenario)은 안전 규칙을 강제할 수 없어 미지원 → SKIPPED.
- read_only면 허용 도메인 안이라도 GET/HEAD/OPTIONS 외 요청(POST·PUT·DELETE 등)은 막고 기록한다.
- 결과에는 항상 emulated=True — Playwright WebKit·모바일 에뮬레이션은 실제 Safari·실기기가 아니다.
"""

import hashlib
import json
import platform
import time
from datetime import datetime
from pathlib import Path

from autouiqa import __version__
from autouiqa.collect.axe import run_axe
from autouiqa.collect.safety import host_allowed, mask_sensitive
from autouiqa.collect.steps import StepError, run_steps
from autouiqa.config import ProjectConfig, Screen, Viewport
from autouiqa.models import Capture, ConsoleMessage, NetworkIssue, RunManifest, ViewportInfo

DOM_EXTRACT_JS = (Path(__file__).parent / "dom_extract.js").read_text(encoding="utf-8")
NAV_TIMEOUT_MS = 30_000
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SETTLE_MS = 300  # networkidle 뒤 폰트·이미지 디코딩 여유
LAYOUT_SETTLE_MAX_MS = 2000
# 촬영 순간에만 적용: will-change 레이어는 소수점 위치에서 페이지를 열 때마다 다르게 그려질 수 있음(내용·위치는 그대로)
SCREENSHOT_STYLE = "*, *::before, *::after { will-change: auto !important; }"
# 보이는 요소 위치 요약(0.01px) — JS로 움직이는 애니메이션은 screenshot(animations="disabled")이 멈추지 못함
LAYOUT_SIG_JS = """() => { let s = ''; for (const el of document.querySelectorAll('body *')) {
  const r = el.getBoundingClientRect(); if (r.width || r.height) s += r.x.toFixed(2) + ',' + r.y.toFixed(2) + ',' + r.width.toFixed(2) + ',' + r.height.toFixed(2) + ';'; }
  return s; }"""


def wait_layout_stable(sample, wait, interval_ms: int = 100, max_ms: int = LAYOUT_SETTLE_MAX_MS) -> bool:
    """앞뒤 측정값이 같아질 때까지 기다림. 끝내 계속 움직이면(자동 넘김 배너 등) False — 수집은 그대로 진행.
    2026-12-11 먹은만큼 확인창: 열림 애니메이션이 덜 끝나 실행마다 위치가 0.02~0.04px 달라져 시각 비교 REVIEW 오탐."""
    prev, waited = sample(), 0
    while waited + interval_ms <= max_ms:
        wait(interval_ms)
        waited += interval_ms
        cur = sample()
        if cur == prev:
            return True
        prev = cur
    return False


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _vp_info(vp: Viewport, browser: str) -> ViewportInfo:
    return ViewportInfo(name=vp.name, width=vp.width, height=vp.height,
                        device_scale_factor=vp.device_scale_factor,
                        is_mobile=vp.is_mobile and browser != "firefox")


def _base_capture(config: ProjectConfig, screen: Screen, browser: str, vp: Viewport, **kw) -> dict:
    return dict(screen_id=screen.id, screen_name=screen.name, state=screen.state, url=config.screen_url(screen),
                browser=browser, platform=f"{platform.system()} {platform.release()}", emulated=True,
                viewport=_vp_info(vp, browser), **kw)


def _partial_logs(err: StepError, screen: Screen):
    return getattr(err, "logs", [])  # 실패한 단계까지의 기록


def capture_page(browser_obj, browser_name: str, config: ProjectConfig, screen: Screen, vp: Viewport,
                 out_dir: Path, pre_capture_js: list[str] | None = None) -> Capture:
    """pre_capture_js: 벤치마크 전용 — 결함 주입 스크립트를 수집 직전에 실행(설정 파일로는 못 씀)."""
    started, t0 = _now(), time.perf_counter()
    if screen.scenario:
        return Capture(**_base_capture(config, screen, browser_name, vp, status="SKIPPED",
                                       reason="Python 시나리오 파일은 미지원(안전 규칙 강제 불가) — steps로 적어 주세요",
                                       started_at=started, duration_sec=0.0))

    ctx_args = {"viewport": {"width": vp.width, "height": vp.height}, "device_scale_factor": vp.device_scale_factor}
    if vp.is_mobile and browser_name != "firefox":  # Firefox는 is_mobile 미지원
        ctx_args.update(is_mobile=True, has_touch=True)
    if config.auth and config.auth.storage_state:
        if not config.auth.storage_state.exists():
            return Capture(**_base_capture(config, screen, browser_name, vp, status="BLOCKED",
                                           reason="인증 storage_state 파일이 없음",
                                           started_at=started, duration_sec=0.0))
        ctx_args["storage_state"] = str(config.auth.storage_state)

    console, page_errors, network = [], [], []
    allowed = config.safety.allowed_domains
    context = browser_obj.new_context(**ctx_args)
    try:
        page = context.new_page()

        def _route(route):
            req = route.request
            if not host_allowed(req.url, allowed):
                network.append(NetworkIssue(url=mask_sensitive(req.url), kind="blocked",
                                            resource_type=req.resource_type, detail="허용 도메인 밖"))
                route.abort()
            elif config.safety.read_only and req.method not in SAFE_METHODS:
                network.append(NetworkIssue(url=mask_sensitive(req.url), kind="blocked",
                                            resource_type=req.resource_type, detail=f"읽기 전용: {req.method} 차단"))
                route.abort()
            else:
                route.continue_()

        page.route("**/*", _route)
        page.on("console", lambda m: console.append(ConsoleMessage(
            type=m.type, text=mask_sensitive(m.text),
            location=mask_sensitive(f"{m.location.get('url', '')}:{m.location.get('lineNumber', '')}") if m.location else None,
        )) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: page_errors.append(mask_sensitive(str(e))))
        page.on("requestfailed", lambda r: network.append(NetworkIssue(
            url=mask_sensitive(r.url), kind="failed", resource_type=r.resource_type,
            detail=mask_sensitive(r.failure or None))) if host_allowed(r.url, allowed) else None)
        page.on("response", lambda r: network.append(NetworkIssue(
            url=mask_sensitive(r.url), kind="http_error", status=r.status,
            resource_type=r.request.resource_type)) if r.status >= 400 else None)

        url = config.screen_url(screen)
        try:
            response = page.goto(url, wait_until="load", timeout=NAV_TIMEOUT_MS)
            try:
                page.wait_for_load_state("networkidle", timeout=10_000)
            except Exception:
                pass  # 폴링하는 페이지는 networkidle이 안 옴 — load까지면 수집은 진행
            page.wait_for_timeout(SETTLE_MS)
        except Exception as e:
            return Capture(**_base_capture(config, screen, browser_name, vp, status="FAILED",
                                           reason=mask_sensitive(f"페이지 열기 실패: {type(e).__name__}: {str(e).splitlines()[0]}"),
                                           browser_version=browser_obj.version, console=console,
                                           page_errors=page_errors, network=network,
                                           started_at=started, duration_sec=round(time.perf_counter() - t0, 2)))

        marker = config.auth.login_url_contains if config.auth else None
        if marker and marker in page.url and marker not in url:  # 로그인 화면 자체를 수집하는 건 제외
            return Capture(**_base_capture(config, screen, browser_name, vp, status="BLOCKED",
                                           reason=f"로그인 화면으로 이동됨({mask_sensitive(page.url)}) — 세션 만료 가능, login 다시 실행",
                                           browser_version=browser_obj.version, console=console,
                                           page_errors=page_errors, network=network,
                                           started_at=started, duration_sec=round(time.perf_counter() - t0, 2)))

        step_logs = []
        if screen.steps:
            try:
                step_logs = run_steps(page, screen.steps, config, config.base_url)
                page.wait_for_timeout(SETTLE_MS)
            except StepError as e:
                return Capture(**_base_capture(config, screen, browser_name, vp, status=e.status,
                                               reason=f"상태 준비 단계 {'차단' if e.status == 'BLOCKED' else '실패'}: {e}",
                                               browser_version=browser_obj.version, steps=_partial_logs(e, screen),
                                               console=console, page_errors=page_errors, network=network,
                                               started_at=started, duration_sec=round(time.perf_counter() - t0, 2)))
        for js in pre_capture_js or []:
            page.evaluate(js)
        if pre_capture_js:
            page.wait_for_timeout(SETTLE_MS)
        wait_layout_stable(lambda: page.evaluate(LAYOUT_SIG_JS), page.wait_for_timeout)
        dom = page.evaluate(DOM_EXTRACT_JS)
        shot_rel = Path(screen.id) / f"{browser_name}_{vp.name}.png"
        shot_abs = out_dir / shot_rel
        shot_abs.parent.mkdir(parents=True, exist_ok=True)
        # 설정의 마스크(현재 시간·광고 등 변하는 영역)는 촬영할 때 가린다 — 찍은 뒤 원본을 고치지 않음
        masks = [m for m in config.masks if not m.screens or screen.id in m.screens]
        masked_regions = []
        for m in masks:
            for i in range(page.locator(m.selector).count()):
                b = page.locator(m.selector).nth(i).bounding_box()
                if b:  # bounding_box는 viewport 기준 → 문서 기준으로
                    sx, sy = page.evaluate("[window.scrollX, window.scrollY]")
                    masked_regions.append({"x": b["x"] + sx, "y": b["y"] + sy, "width": b["width"], "height": b["height"]})
        page.screenshot(path=str(shot_abs), full_page=True, animations="disabled", caret="hide", style=SCREENSHOT_STYLE,
                        mask=[page.locator(m.selector) for m in masks], mask_color="#FF00FF")
        # 접근성 검사는 스크린샷·DOM 수집 뒤(axe가 페이지에 스크립트를 더해도 증빙엔 영향 없음)
        axe = None if {"A11Y", "A11Y-AXE"} & set(config.checks.disabled) else run_axe(page, [m.selector for m in masks])

        return Capture(**_base_capture(
            config, screen, browser_name, vp,
            status="OK", final_url=mask_sensitive(page.url), http_status=response.status if response else None,
            browser_version=browser_obj.version, screenshot=shot_rel.as_posix(),
            masked_selectors=[m.selector for m in masks], masked_regions=masked_regions,
            screenshot_sha256=_sha256(shot_abs), title=dom["title"], lang=dom["lang"],
            document=dom["document"], elements=dom["elements"], steps=step_logs, console=console,
            page_errors=page_errors, network=network, axe=axe,
            started_at=started, duration_sec=round(time.perf_counter() - t0, 2),
        ))
    finally:
        context.close()


def collect(config: ProjectConfig, out_root: Path, config_path: Path | None = None,
            browsers: list[str] | None = None, viewports: list[str] | None = None,
            screens: list[str] | None = None, run_id: str | None = None,
            pre_capture_js: dict[str, list[str]] | None = None) -> tuple[Path, RunManifest]:
    """pre_capture_js: 화면 id → 수집 직전 실행할 스크립트(벤치마크 결함 주입 전용, CLI·설정에 노출 안 함)."""
    from playwright.sync_api import sync_playwright

    run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = out_root / run_id
    out_dir.mkdir(parents=True, exist_ok=False)  # 이전 실행 결과를 덮어쓰지 않음
    started, t0 = _now(), time.perf_counter()

    sel_browsers = [b for b in config.browsers if not browsers or b in browsers]
    sel_screens = [s for s in config.screens if not screens or s.id in screens]
    vp_by_name = {v.name: v for v in config.viewports}

    capture_files, counts = [], {}
    seen: dict[tuple, tuple[str, Capture]] = {}
    shared: dict[str, str] = {}
    with sync_playwright() as p:
        for bname in sel_browsers:
            browser_obj = getattr(p, bname).launch()
            try:
                for screen in sel_screens:
                    names = screen.viewports or list(vp_by_name)
                    for vname in names:
                        if viewports and vname not in viewports:
                            continue
                        rel = Path(screen.id) / f"{bname}_{vname}.json"
                        key = (bname, vname, page_key(config, screen))
                        if key in seen:  # 같은 페이지·같은 준비 단계 → 다시 열지 않고 앞 수집 결과를 공유
                            first_rel, first_cap = seen[key]
                            cap = first_cap.model_copy(update={
                                "screen_id": screen.id, "screen_name": screen.name, "state": screen.state,
                                "shared_from": first_rel})
                            shared[rel.as_posix()] = first_rel
                        else:
                            cap = capture_page(browser_obj, bname, config, screen, vp_by_name[vname], out_dir,
                                               (pre_capture_js or {}).get(screen.id))
                            seen[key] = (rel.as_posix(), cap)
                        (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                        (out_dir / rel).write_text(cap.model_dump_json(indent=1), encoding="utf-8")
                        capture_files.append(rel.as_posix())
                        counts[cap.status] = counts.get(cap.status, 0) + 1
                        print(f"  [{cap.status}] {screen.id} · {bname} · {vname}"
                              f"{' — ' + cap.reason if cap.reason else ''}"
                              f"{f' (같은 페이지: {cap.shared_from} 공유)' if cap.shared_from else ''}"
                              f"{f' (요소 {len(cap.elements)}개)' if cap.status == 'OK' else ''}")
            finally:
                browser_obj.close()

    cfg_hash = _sha256(config_path) if config_path and config_path.exists() else \
        hashlib.sha256(config.model_dump_json().encode()).hexdigest()
    manifest = RunManifest(run_id=run_id, project=config.name, config_sha256=cfg_hash, tool_version=__version__,
                           started_at=started, duration_sec=round(time.perf_counter() - t0, 2),
                           captures=capture_files, counts=counts, shared=shared,
                           page_loads=sum(1 for c in capture_files if c not in shared))
    (out_dir / "run.json").write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
    return out_dir, manifest


def page_key(config: ProjectConfig, screen: Screen) -> str:
    """페이지 상태가 같은지 판단하는 키 — URL + 준비 단계 + 촬영 마스크 + 시나리오 파일이 모두 같으면 같은 페이지."""
    masks = sorted(m.selector for m in config.masks if not m.screens or screen.id in m.screens)
    raw = json.dumps({"url": config.screen_url(screen), "steps": [st.model_dump() for st in screen.steps],
                      "masks": masks, "scenario": str(screen.scenario) if screen.scenario else None},
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_capture(path: Path) -> Capture:
    return Capture.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
