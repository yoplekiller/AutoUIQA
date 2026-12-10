"""AI 보조 (Phase 4) — Mock·가짜 HTTP로만, 네트워크·비용 없음."""

import hashlib
import json

import numpy as np
import pytest
from PIL import Image

from autouiqa.ai.review import AIError, gemini_provider, mock_provider, parse_answer, plan, run_ai_review
from autouiqa.checks.engine import run_checks
from autouiqa.config import ProjectConfig
from autouiqa.models import CheckReport
from autouiqa.report.build import build_report
from tests.test_checks import _cap, _el


def _cfg(**ai):
    return ProjectConfig.model_validate({
        "name": "t", "base_url": "http://127.0.0.1:8000",
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/"}],
        "checks": {"disabled": ["A11Y", "RESPONSIVE", "VISUAL"]}, "ai": ai})


@pytest.fixture
def run(tmp_path):
    rd = tmp_path / "run"
    (rd / "home").mkdir(parents=True)
    Image.fromarray(np.full((800, 1280, 3), 255, dtype=np.uint8)).save(rd / "home" / "chromium_d.png")
    sha = hashlib.sha256((rd / "home" / "chromium_d.png").read_bytes()).hexdigest()
    els = [_el(i, f"연속  공백 {i}", x=10, y=40 * i, double_space=True) for i in range(3)]
    cap = _cap(els).model_copy(update={"screenshot": "home/chromium_d.png", "screenshot_sha256": sha})
    (rd / "home" / "chromium_d.json").write_text(cap.model_dump_json(), encoding="utf-8")
    (rd / "run.json").write_text(json.dumps({"run_id": "R", "project": "t", "config_sha256": "", "tool_version": "0",
                                             "started_at": "t", "duration_sec": 0, "captures": ["home/chromium_d.json"],
                                             "counts": {"OK": 1}}), encoding="utf-8")
    run_checks(_cfg(), rd)
    return rd


def _report(rd):
    return CheckReport.model_validate_json((rd / "checks.json").read_text(encoding="utf-8"))


def test_off_by_default(run):
    with pytest.raises(AIError, match="꺼져"):
        run_ai_review(_cfg(), run)


def test_plan_counts_groups_and_cost_and_limit(run):
    p = plan(_cfg(enabled=True, provider="mock", max_calls=2, est_cost_per_call_krw=9), _report(run))
    assert (p["targets"], p["calls"], p["skipped_by_limit"], p["est_cost_krw"]) == (3, 2, 1, 18)


def test_mock_review_adds_evidence_without_changing_status(run):
    before = {r.fingerprint: r.status for r in _report(run).results}
    usage = run_ai_review(_cfg(enabled=True, provider="mock"), run)
    rep = _report(run)
    assert {r.fingerprint: r.status for r in rep.results} == before  # 판정 그대로
    ai_ev = [e for r in rep.results for e in r.evidence if e.type == "AI_SUGGESTED"]
    assert len(ai_ev) == 3 and "AI 참고 의견" in ai_ev[0].quote
    assert usage["calls"] == 3 and rep.ai_usage["calls"] == 3
    assert not (run / "ai_crops").exists()  # 보낸 이미지 임시 파일 남기지 않음
    build_report(run)
    html = (run / "report.html").read_text(encoding="utf-8")
    assert "AI는 판정을 바꾸지 않았습니다" in html and "AI 참고 의견" in html


def test_gemini_request_shape_key_in_header_only_and_cost(run):
    sent = {}

    def fake_post(url, headers, body):
        sent.update(url=url, headers=headers, body=body)
        return {"candidates": [{"content": {"parts": [{"text": '{"verdict": "likely_defect", "reason": "글자 사이가 넓음"}'}]}}],
                "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 50}}

    call = gemini_provider("gemini-test", "SECRET-KEY-123", post=fake_post)
    cfg = _cfg(enabled=True, provider="gemini", model="gemini-test", send_external=True, max_calls=1,
               price_input_usd_per_mtok=0.3, price_output_usd_per_mtok=2.5, krw_per_usd=1400)
    usage = run_ai_review(cfg, run, provider=call)
    assert "SECRET-KEY-123" not in sent["url"] and sent["headers"]["x-goog-api-key"] == "SECRET-KEY-123"
    parts = sent["body"]["contents"][0]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "image/png" and "TEXT-DOUBLE-SPACE" in parts[0]["text"]
    assert usage["verdicts"]["likely_defect"] == 1
    assert usage["cost_krw"] == round((1000 / 1e6 * 0.3 + 50 / 1e6 * 2.5) * 1400, 1)


def test_gemini_error_does_not_leak_key():
    def boom(url, headers, body):
        raise RuntimeError(f"401 for key {headers['x-goog-api-key']}")
    with pytest.raises(AIError) as e:
        gemini_provider("m", "SECRET-KEY-123", post=boom)("p", b"x")
    assert "SECRET" not in str(e.value)


def test_missing_key_env(run, monkeypatch):
    monkeypatch.delenv("AUQ_TEST_KEY", raising=False)
    cfg = _cfg(enabled=True, provider="gemini", model="m", send_external=True, api_key_env="AUQ_TEST_KEY")
    with pytest.raises(AIError, match="AUQ_TEST_KEY"):
        run_ai_review(cfg, run)


def test_bad_answer_becomes_unsure():
    assert parse_answer("결함입니다!").verdict == "unsure"
    assert parse_answer('{"verdict": "FAIL"}').verdict == "unsure"  # 약속 밖 값
    assert parse_answer('```json\n{"verdict": "likely_intended", "reason": "장식"}\n```').verdict == "likely_intended"
    assert mock_provider("p", b"img").verdict == "unsure"


def test_design_pair_sent_when_screen_has_figma_image(run, tmp_path):
    snap_dir = tmp_path / "design"
    snap_dir.mkdir()
    Image.fromarray(np.full((800, 1280, 3), 200, dtype=np.uint8)).save(snap_dir / "f.png")
    (snap_dir / "snap.json").write_text(json.dumps({"source": "figma-mcp", "created_at": "t", "frames": [
        {"file_key": "k" * 22, "node_id": "1:2", "name": "홈", "width": 1280, "height": 800, "image": "f.png",
         "nodes": [{"id": f"9:{i}", "name": "t", "type": "TEXT", "path": "", "x": 10, "y": 200 + 40 * i, "width": 100,
                    "height": 20, "text": f"연속  공백 {i}"} for i in range(3)]}]}),
        encoding="utf-8")
    cfg = ProjectConfig.model_validate({
        "name": "t", "base_url": "http://127.0.0.1:8000",
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/", "figma": {"file_key": "k" * 22, "node_id": "1:2"}}],
        "sources": {"design_snapshot": str(snap_dir / "snap.json")},
        "checks": {"disabled": ["A11Y", "RESPONSIVE", "VISUAL"]},
        "ai": {"enabled": True, "provider": "mock"}})
    seen = []

    def spy(prompt, png):
        seen.append((prompt, Image.open(__import__("io").BytesIO(png)).size))
        return mock_provider(prompt, png)

    usage = run_ai_review(cfg, run, provider=spy, checks=["TEXT-DOUBLE-SPACE"])
    assert usage["with_design"] == 3
    assert all("Figma 시안" in p for p, _ in seen)
    w, h = seen[0][1]
    assert w > h  # 시안 | 실제 가로로 두 장


def test_design_pair_skipped_when_no_matching_layer(run, tmp_path):
    snap_dir = tmp_path / "d2"
    snap_dir.mkdir()
    Image.fromarray(np.full((800, 1280, 3), 200, dtype=np.uint8)).save(snap_dir / "f.png")
    (snap_dir / "snap.json").write_text(json.dumps({"source": "figma-mcp", "created_at": "t", "frames": [
        {"file_key": "k" * 22, "node_id": "1:2", "name": "홈", "width": 1280, "height": 800, "nodes": [], "image": "f.png"}]}),
        encoding="utf-8")
    cfg = ProjectConfig.model_validate({
        "name": "t", "base_url": "http://127.0.0.1:8000", "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/", "figma": {"file_key": "k" * 22, "node_id": "1:2"}}],
        "sources": {"design_snapshot": str(snap_dir / "snap.json")}, "checks": {"disabled": ["A11Y", "RESPONSIVE", "VISUAL"]},
        "ai": {"enabled": True, "provider": "mock"}})
    assert run_ai_review(cfg, run).get("with_design", 0) == 0  # 엉뚱한 곳을 시안이라고 보내지 않음


def test_check_filter_limits_targets(run):
    assert plan(_cfg(enabled=True, provider="mock"), _report(run), ["VISUAL-DIFF"])["targets"] == 0
