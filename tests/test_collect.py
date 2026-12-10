"""수집기 통합 테스트 (Phase 1-2) — 로컬 정적 HTML을 127.0.0.1에서 띄워 실제 브라우저로 수집.

외부 네트워크는 쓰지 않는다(외부 도메인 요청은 수집기가 막는지 확인하는 용도로만 페이지에 있음).
브라우저가 설치돼 있지 않으면 건너뛴다.
"""

import functools
import hashlib
import http.server
import json
import threading
from pathlib import Path

import pytest

from autouiqa.config import ProjectConfig

SITE = Path(__file__).parent / "fixtures" / "site"
pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def site_url():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _config(base_url, browsers=("chromium",)):
    return ProjectConfig.model_validate({
        "name": "fixture",
        "base_url": base_url,
        "browsers": list(browsers),
        "viewports": [
            {"name": "mobile", "width": 390, "height": 844, "is_mobile": True},
            {"name": "desktop", "width": 1280, "height": 800},
        ],
        "screens": [
            {"id": "home", "name": "홈", "url": "/index.html"},
            {"id": "flow", "name": "시나리오 화면", "url": "/index.html", "scenario": "flow.py", "viewports": ["desktop"]},
        ],
        "masks": [{"selector": "#name", "reason": "입력값", "screens": ["home"]}],
    })


def _can_launch(name):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            getattr(p, name).launch().close()
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def chromium_run(site_url, tmp_path_factory):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    from autouiqa.collect.browser import collect
    out_root = tmp_path_factory.mktemp("runs")
    out_dir, manifest = collect(_config(site_url), out_root, run_id="r1")
    return out_root, out_dir, manifest


def _cap(out_dir, rel):
    from autouiqa.collect.browser import load_capture
    return load_capture(out_dir / rel)


def _el(cap, testid):
    return next(e for e in cap.elements if e.testid == testid)


def test_manifest_and_files(chromium_run):
    _, out_dir, manifest = chromium_run
    assert manifest.counts == {"OK": 2, "SKIPPED": 1}
    assert sorted(manifest.captures) == ["flow/chromium_desktop.json", "home/chromium_desktop.json", "home/chromium_mobile.json"]
    saved = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
    assert saved["run_id"] == "r1"


def test_screenshot_saved_with_hash(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    shot = out_dir / cap.screenshot
    assert cap.status == "OK" and shot.exists()
    assert hashlib.sha256(shot.read_bytes()).hexdigest() == cap.screenshot_sha256
    assert cap.emulated is True and cap.http_status == 200 and cap.lang == "ko"


def test_dom_facts_needed_by_checks(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    assert _el(cap, "title").text == "오늘 누가 같이 먹었나요?" and _el(cap, "title").role == "heading"
    cut = _el(cap, "cut")
    assert cut.scroll["scrollWidth"] > cut.scroll["clientWidth"] and cut.styles["textOverflow"] == "clip"
    assert _el(cap, "ell").styles["textOverflow"] == "ellipsis"
    assert _el(cap, "off").bbox.x >= 2000
    assert cap.document.scroll_width > cap.document.inner_width  # 화면 밖 요소 때문에 가로 스크롤
    assert _el(cap, "next").form.disabled is True
    name_input = next(e for e in cap.elements if e.id == "name")
    assert name_input.form.placeholder == "ex)재민" and name_input.name == "참여자 이름"
    assert name_input.form.value_length == len("secret-value")
    assert "secret-value" not in (out_dir / "home/chromium_desktop.json").read_text(encoding="utf-8")


def test_image_facts(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    broken = _el(cap, "broken")
    assert broken.image.natural_width == 0 and broken.image.has_alt_attr is False
    stretched = _el(cap, "stretched")
    assert (stretched.image.natural_width, stretched.image.natural_height) == (100, 100)
    assert (stretched.bbox.width, stretched.bbox.height) == (200, 50) and stretched.styles["objectFit"] == "fill"
    assert _el(cap, "ok-img").image.alt == "정사각형"


def test_network_console_and_blocking(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    blocked = [n.url for n in cap.network if n.kind == "blocked"]
    assert any("tracker.example.net" in u for u in blocked)
    assert any("api.outside.example.org" in u for u in blocked) and not any("XYZ" in u for u in blocked)
    assert any(n.kind == "http_error" and n.status == 404 and n.url.endswith("missing.png") for n in cap.network)
    texts = [c.text for c in cap.console if c.type == "error"]
    assert any("결제 실패" in t for t in texts)
    assert not any("abc123" in t or "user@example.com" in t for t in texts)


def test_hidden_element_marked_not_visible(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    hidden = next(e for e in cap.elements if e.text == "숨은 문구")
    assert hidden.visible is False


def test_mobile_viewport_recorded_as_emulation(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_mobile.json")
    assert cap.viewport.is_mobile is True and cap.emulated is True
    assert cap.document.client_width == 390  # 레이아웃 viewport(meta viewport 기준)


def test_scenario_screen_is_skipped_not_faked(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "flow/chromium_desktop.json")
    assert cap.status == "SKIPPED" and "steps" in cap.reason and cap.screenshot is None


def test_existing_run_is_not_overwritten(chromium_run, site_url):
    from autouiqa.collect.browser import collect
    out_root, _, _ = chromium_run
    with pytest.raises(FileExistsError):
        collect(_config(site_url), out_root, run_id="r1")


@pytest.mark.parametrize("engine", ["firefox", "webkit"])
def test_other_engines_collect_same_facts(engine, site_url, tmp_path):
    if not _can_launch(engine):
        pytest.skip(f"{engine} 미설치")
    from autouiqa.collect.browser import collect, load_capture
    out_dir, manifest = collect(_config(site_url, browsers=[engine]), tmp_path, screens=["home"],
                                viewports=["desktop"], run_id="e")
    cap = load_capture(out_dir / f"home/{engine}_desktop.json")
    assert cap.status == "OK" and cap.browser == engine
    assert _el(cap, "broken").image.natural_width == 0
    assert any(n.kind == "blocked" for n in cap.network)


def test_mask_applied_at_capture(chromium_run):
    _, out_dir, _ = chromium_run
    cap = _cap(out_dir, "home/chromium_desktop.json")
    assert cap.masked_selectors == ["#name"]
    from PIL import Image
    box = next(e for e in cap.elements if e.id == "name").bbox
    img = Image.open(out_dir / cap.screenshot).convert("RGB")
    assert img.getpixel((int(box.x + box.width / 2), int(box.y + box.height / 2))) == (255, 0, 255)


def test_check_and_report_on_real_capture(chromium_run, site_url):
    """수집 → 검사 → 리포트 전체 흐름. 넣어 둔 결함이 묶음으로 나오고, 원본 스크린샷은 그대로."""
    from autouiqa.checks.engine import run_checks
    from autouiqa.report.build import build_report
    _, out_dir, _ = chromium_run
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in out_dir.glob("home/*.png")}
    run_checks(_config(site_url), out_dir)
    html_path, defects = build_report(out_dir)
    fails = {d.check_id for d in defects if d.status == "FAIL"}
    assert {"TEXT-TRUNCATION", "LAYOUT-HSCROLL", "LAYOUT-OFFSCREEN", "IMAGE-LOAD", "IMAGE-RATIO", "IMAGE-ALT"} <= fails
    trunc = next(d for d in defects if d.check_id == "TEXT-TRUNCATION")
    assert len(trunc.occurrences) == 2 and all(o.evidence_image for o in trunc.occurrences)
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in out_dir.glob("home/*.png")}
    assert html_path.exists() and (out_dir / "defects.json").exists()


# ── 상태 준비 단계(steps) ──
def _flow_config(base_url, steps, **safety):
    return ProjectConfig.model_validate({
        "name": "flow", "base_url": base_url,
        "viewports": [{"name": "desktop", "width": 1280, "height": 800}],
        "safety": safety or {},
        "screens": [{"id": "s", "name": "상태", "url": "/flow.html", "steps": steps}],
    })


def _run_flow(site_url, tmp_path, steps, **safety):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    from autouiqa.collect.browser import collect, load_capture
    out_dir, _ = collect(_flow_config(site_url, steps, **safety), tmp_path, run_id="f")
    return load_capture(out_dir / "s/chromium_desktop.json")


def test_steps_build_state_before_capture(site_url, tmp_path):
    cap = _run_flow(site_url, tmp_path, [
        {"action": "fill", "selector": "#name", "value": "재민"},
        {"action": "click", "testid": "add"},
        {"action": "fill", "role": "textbox", "name": "참여자 이름", "value": "민수"},
        {"action": "click", "role": "button", "name": "추가"},
        {"action": "wait_for", "text": "민수"},
    ])
    assert cap.status == "OK" and [s.status for s in cap.steps] == ["OK"] * 5
    texts = [e.text for e in cap.elements if e.visible]
    assert "재민" in texts and "민수" in texts and "아직 등록된 참여자가 없어요." not in texts
    assert next(e for e in cap.elements if e.testid == "next").form.disabled is False
    assert cap.steps[0].detail == "입력 2자"
    assert not any("재민" in (st.detail or "") + st.target for st in cap.steps)  # 입력값은 단계 기록에 안 남김


def test_local_storage_and_reload(site_url, tmp_path):
    cap = _run_flow(site_url, tmp_path, [
        {"action": "local_storage", "items": {"people": '["가","나","다"]'}},
        {"action": "reload"},
    ])
    assert cap.status == "OK" and [e.text for e in cap.elements if e.tag == "li"] == ["가", "나", "다"]


def test_blocked_word_click_is_refused(site_url, tmp_path):
    cap = _run_flow(site_url, tmp_path, [{"action": "click", "testid": "pay"}])
    assert cap.status == "BLOCKED" and "결제" in cap.reason and cap.screenshot is None and not cap.elements
    assert cap.steps[-1].status == "BLOCKED"


def test_ambiguous_or_missing_target_fails(site_url, tmp_path):
    cap = _run_flow(site_url, tmp_path, [{"action": "click", "text": "중복"}])
    assert cap.status == "FAILED" and "2개" in cap.reason
    cap = _run_flow(site_url, tmp_path / "b", [{"action": "click", "testid": "nope"}])
    assert cap.status == "FAILED" and "찾지 못함" in cap.reason


def test_read_only_blocks_post_requests(site_url, tmp_path):
    cap = _run_flow(site_url, tmp_path, [{"action": "click", "testid": "save"}, {"action": "wait_for", "selector": "#save-result:not(:empty)"}])
    assert cap.status == "OK"
    assert any(n.kind == "blocked" and "POST" in (n.detail or "") for n in cap.network)
    assert any(e.text == "저장 요청 막힘" for e in cap.elements)


def test_env_value_missing_is_blocked(site_url, tmp_path, monkeypatch):
    monkeypatch.delenv("AUQ_TEST_PW", raising=False)
    cap = _run_flow(site_url, tmp_path, [{"action": "fill", "selector": "#name", "value_env": "AUQ_TEST_PW"}])
    assert cap.status == "BLOCKED" and "AUQ_TEST_PW" in cap.reason
    monkeypatch.setenv("AUQ_TEST_PW", "s3cr3t-value")
    cap = _run_flow(site_url, tmp_path / "b", [{"action": "fill", "selector": "#name", "value_env": "AUQ_TEST_PW"}])
    assert cap.status == "OK" and "s3cr3t" not in cap.model_dump_json()


def test_design_check_on_real_browser_styles(site_url, tmp_path):
    """실제 브라우저 계산 스타일(px·rgb·font-weight 문자열)이 디자인 비교에서 제대로 읽히는지."""
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    from autouiqa.checks.engine import run_checks
    from autouiqa.collect.browser import collect
    from autouiqa.sources.design_snapshot import snapshot_from_rest
    frame = {"x": 0, "y": 0, "width": 390, "height": 844}
    rest = {"version": "1", "nodes": {"9:1": {"document": {
        "id": "9:1", "name": "flow", "type": "FRAME", "absoluteBoundingBox": frame, "children": [
            {"id": "9:2", "name": "title", "type": "TEXT", "characters": "참여자 등록",
             "absoluteBoundingBox": {"x": 8, "y": 21, "width": 200, "height": 37},
             "style": {"fontSize": 24, "fontWeight": 700},
             "fills": [{"type": "SOLID", "color": {"r": 0, "g": 0, "b": 0, "a": 1}}]},
        ]}}}}
    snap = tmp_path / "design.json"
    snap.write_text(snapshot_from_rest([("K", rest)]).model_dump_json(), encoding="utf-8")
    cfg = ProjectConfig.model_validate({
        "name": "d", "base_url": site_url,
        "viewports": [{"name": "390", "width": 390, "height": 844, "is_mobile": True}],
        "screens": [{"id": "s", "name": "상태", "url": "/flow.html", "figma": {"file_key": "K", "node_id": "9:1"}}],
        "sources": {"design_snapshot": str(snap)},
    })
    out_dir, _ = collect(cfg, tmp_path / "runs", run_id="d")
    rs = [r for r in run_checks(cfg, out_dir).results if r.check_id.startswith("DESIGN")]
    font = [r for r in rs if r.check_id == "DESIGN-FONT" and r.status == "FAIL"]
    assert [(r.expected, r.actual) for r in font] == [("24px", "32px")]  # h1 기본 2em = 32px
    assert next(r for r in rs if r.check_id == "DESIGN-COLOR").status == "PASS"  # 검정 = rgb(0, 0, 0)
    assert next(r for r in rs if r.check_id == "DESIGN-TEXT").status == "PASS"


# ── 같은 페이지 묶기 ──
def test_same_page_screens_load_once_and_page_checks_not_repeated(tmp_path):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    import threading as th
    hits = {"n": 0}
    lock = th.Lock()

    class Counting(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(SITE), **k)

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/index.html"):
                with lock:
                    hits["n"] += 1
            super().do_GET()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Counting)
    th.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    spec = tmp_path / "spec.md"
    spec.write_text('## 1. 위\n- "오늘 누가 같이 먹었나요?"\n## 2. 아래\n- "참여자 이름"\n', encoding="utf-8")
    try:
        from autouiqa.checks.engine import run_checks
        from autouiqa.collect.browser import collect
        from autouiqa.report.build import build_report
        cfg = ProjectConfig.model_validate({
            "name": "s", "base_url": base,
            "viewports": [{"name": "d", "width": 1280, "height": 800}],
            "screens": [{"id": "top", "name": "위", "url": "/index.html", "spec_refs": ["1. 위"]},
                        {"id": "bottom", "name": "아래", "url": "/index.html", "spec_refs": ["2. 아래"]},
                        {"id": "other", "name": "상태 다름", "url": "/index.html",
                         "steps": [{"action": "wait", "ms": 10}]}],
            "sources": {"spec_files": [str(spec)]},
        })
        out_dir, manifest = collect(cfg, tmp_path / "runs", run_id="s")
        assert hits["n"] == 2 and manifest.page_loads == 2  # top·bottom은 한 번, 단계가 다른 other는 따로
        assert manifest.shared == {"bottom/chromium_d.json": "top/chromium_d.json"}
        report = run_checks(cfg, out_dir)
        by_screen = {}
        for r in report.results:
            by_screen.setdefault(r.screen_id, set()).add(r.check_id)
        assert by_screen["bottom"] == {"SPEC-TEXT", "DESIGN-TEXT"}  # 페이지 단위 검사는 top에서만
        assert "TEXT-TRUNCATION" in by_screen["top"] and "TEXT-TRUNCATION" in by_screen["other"]
        spec_rs = {r.screen_id: r.status for r in report.results if r.check_id == "SPEC-TEXT"}
        assert spec_rs == {"top": "PASS", "bottom": "PASS", "other": "NOT_APPLICABLE"}
        trunc = [d for d in build_report(out_dir)[1] if d.check_id == "TEXT-TRUNCATION"]
        assert sorted(d.screen_id for d in trunc) == ["other", "top"]  # bottom은 top과 공유라 반복 없음, other는 다른 상태
        assert "공유" in (out_dir / "report.html").read_text(encoding="utf-8")
    finally:
        server.shutdown()


# ── 시각 회귀 (Phase 3-1) ──
def test_visual_regression_unchanged_passes_and_text_change_found(tmp_path):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    import shutil
    from autouiqa.checks.engine import run_checks
    from autouiqa.checks.visual import approve
    from autouiqa.collect.browser import collect
    site = tmp_path / "site"
    shutil.copytree(SITE, site)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = ProjectConfig.model_validate({
            "name": "v", "base_url": f"http://127.0.0.1:{server.server_address[1]}",
            "viewports": [{"name": "m", "width": 390, "height": 844, "is_mobile": True}],
            "screens": [{"id": "home", "name": "홈", "url": "/index.html"}],
            "sources": {"baseline_dir": str(tmp_path / "base")},
        })
        run1, _ = collect(cfg, tmp_path / "runs", run_id="r1")
        approve(cfg, run1)
        run2, _ = collect(cfg, tmp_path / "runs", run_id="r2")  # 바꾼 것 없음 → 오탐 없어야 함
        vis = [r for r in run_checks(cfg, run2).results if r.check_id == "VISUAL-DIFF"]
        assert [r.status for r in vis] == ["PASS"], [r.message for r in vis]

        page = site / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace("오늘 누가 같이 먹었나요?", "오늘 누구랑 먹었나요?"),
                        encoding="utf-8")
        run3, _ = collect(cfg, tmp_path / "runs", run_id="r3")
        vis = [r for r in run_checks(cfg, run3).results if r.check_id == "VISUAL-DIFF"]
        assert vis and all(r.status == "REVIEW_REQUIRED" for r in vis)
        assert any("오늘 누구랑" in r.message for r in vis), [r.message for r in vis]
    finally:
        server.shutdown()


# ── 반응형 (Phase 3-2) ──
@pytest.mark.parametrize("browser", ["chromium", "webkit"])
def test_responsive_checks_on_real_layout(site_url, tmp_path, browser):
    if not _can_launch(browser):
        pytest.skip(f"{browser} 미설치")
    from autouiqa.checks.engine import run_checks
    from autouiqa.collect.browser import collect
    cfg = ProjectConfig.model_validate({
        "name": "r", "base_url": site_url, "browsers": [browser],
        "viewports": [{"name": "m", "width": 390, "height": 844, "is_mobile": True}],
        "screens": [{"id": "resp", "name": "반응형", "url": "/responsive.html"}],
    })
    run, _ = collect(cfg, tmp_path / "runs", run_id="r")
    rs = run_checks(cfg, run).results
    ov = [r for r in rs if r.check_id == "LAYOUT-TEXT-OVERLAP" and r.status == "REVIEW_REQUIRED"]
    assert len(ov) == 1 and "12,000원" in ov[0].message and "무료배송" in ov[0].message, [r.message for r in ov]
    tt = sorted(r.message.split("'")[1] for r in rs if r.check_id == "A11Y-TOUCH-TARGET" and r.status == "REVIEW_REQUIRED")
    assert tt == ["더하기", "빼기"], tt  # 닫기(간격)·약관 링크(문장 속)·체크박스(라벨)·확인(큼)은 예외


# ── 접근성 axe (Phase 3-3) ──
@pytest.mark.parametrize("browser", ["chromium", "webkit"])
def test_axe_finds_injected_violations_without_network(site_url, tmp_path, browser):
    if not _can_launch(browser):
        pytest.skip(f"{browser} 미설치")
    from autouiqa.checks.engine import run_checks
    from autouiqa.collect.browser import collect
    cfg = ProjectConfig.model_validate({
        "name": "a", "base_url": site_url, "browsers": [browser],
        "viewports": [{"name": "m", "width": 390, "height": 844, "is_mobile": True}],
        "screens": [{"id": "a11y", "name": "접근성", "url": "/a11y.html"}],
    })
    run, _ = collect(cfg, tmp_path / "runs", run_id="a")
    cap = json.loads((run / "a11y" / f"{browser}_m.json").read_text(encoding="utf-8"))
    assert cap["axe"]["error"] is None and cap["axe"]["version"] == "4.14.1"
    assert not [n for n in cap["network"] if "127.0.0.1" not in n["url"]]  # axe는 파일에서 — 외부 요청 없음
    fails = {r.message.split("]")[0].strip("[") for r in run_checks(cfg, run).results
             if r.check_id == "A11Y-AXE" and r.status == "FAIL"}
    assert fails == {"button-name", "label", "link-name", "color-contrast"}, fails


# ── 로그인 세션 저장 ──
def test_login_saves_storage_state_and_collect_uses_it(site_url, tmp_path):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    from autouiqa.collect.browser import collect
    from autouiqa.collect.login import LoginError, save_login
    state = tmp_path / "storage_state.json"  # tmp_path는 git 저장소 밖 → 무시 확인은 건너뜀
    cfg = ProjectConfig.model_validate({
        "name": "l", "base_url": site_url, "auth": {"storage_state": str(state)},
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/index.html"}]})
    info = save_login(cfg, url="/login.html", headless=True, wait=lambda: None)
    assert info["cookies"] == 1 and info["earliest_expiry"]
    assert "session_id" in state.read_text(encoding="utf-8")
    with pytest.raises(LoginError, match="이미"):
        save_login(cfg, url="/login.html", headless=True, wait=lambda: None)
    run, _ = collect(cfg, tmp_path / "runs", run_id="l")  # 저장한 세션으로 수집
    assert json.loads((run / "home" / "chromium_d.json").read_text(encoding="utf-8"))["status"] == "OK"


def test_login_refuses_path_not_gitignored(tmp_path):
    import subprocess
    from autouiqa.collect.login import LoginError, save_login
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    cfg = ProjectConfig.model_validate({
        "name": "l", "base_url": "http://127.0.0.1:1", "auth": {"storage_state": str(tmp_path / "session.json")},
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/"}]})
    with pytest.raises(LoginError, match="git 무시 대상이 아닙니다"):
        save_login(cfg, headless=True, wait=lambda: None)
    assert not (tmp_path / "session.json").exists()


def test_redirect_to_login_page_is_blocked_as_session_expired(site_url, tmp_path):
    if not _can_launch("chromium"):
        pytest.skip("chromium 미설치")
    from autouiqa.collect.browser import collect
    cfg = ProjectConfig.model_validate({
        "name": "e", "base_url": site_url, "auth": {"login_url_contains": "login-page"},
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "me", "name": "내 정보", "url": "/needs-login.html"},
                    {"id": "login", "name": "로그인 화면", "url": "/login-page.html"}]})
    run, _ = collect(cfg, tmp_path / "runs", run_id="e")
    me = json.loads((run / "me" / "chromium_d.json").read_text(encoding="utf-8"))
    assert me["status"] == "BLOCKED" and "세션 만료" in me["reason"]
    assert json.loads((run / "login" / "chromium_d.json").read_text(encoding="utf-8"))["status"] == "OK"
