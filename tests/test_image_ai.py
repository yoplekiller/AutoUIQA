"""오류 이미지 AI 보조 (Defect Image Analysis Phase 6) — 네트워크 없이 가짜 제공자만."""

import io
import json

import numpy as np
import pytest
from PIL import Image

from autouiqa.ai.image_review import ImageAIOptions, make_crop, plan_image_ai, run_image_ai, spent_today
from autouiqa.ai.review import AIAnswer, AIError
from autouiqa.image_analysis import ImageJob, analyze_image
from autouiqa.models import Capture, CheckReport
from autouiqa.report.image_report import finalize_image_report
from test_image_analysis import _ocr, _screen

SECRET = (10, 200, 10)  # 개인정보 자리(초록) — 어디에도 나가면 안 됨


def _review_run(tmp_path, masks=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    # 기획서 없이 OCR 불일치 → 확인 필요(위치 있음) 여러 건. 마스크 자리는 초록 '개인정보'
    err = _screen(tmp_path / "err.png", [(20, 20, 80, 14, (51, 61, 75)), (20, 60, 80, 14, (51, 61, 75)),
                                         (200, 20, 60, 14, SECRET)])
    base = _screen(tmp_path / "base.png", [(20, 20, 70, 14, (51, 61, 75)), (20, 60, 70, 14, (51, 61, 75)),
                                           (200, 20, 60, 14, SECRET)])
    job = ImageJob(image=err, baseline=base, masks_px=masks or [])
    run_dir, _ = analyze_image(job, tmp_path / "runs", _ocr(("가나다라", 20, 20, 80, 14), ("마바사아", 20, 60, 80, 14)),
                               baseline_ocr=_ocr(("가나다", 20, 20, 70, 14), ("마바사", 20, 60, 70, 14)))
    return run_dir


def _opts(tmp_path, **kw):
    return ImageAIOptions(cache_dir=tmp_path / "home" / "ai_cache", **kw)


class Recorder:
    def __init__(self, fail=False):
        self.calls, self.images, self.fail = 0, [], fail

    def __call__(self, prompt, png):
        self.calls += 1
        self.images.append(png)
        if self.fail:
            raise AIError("Gemini 호출 실패: URLError")
        return AIAnswer("likely_defect", "글자가 늘어남", 300, 20)


def _reviews(run_dir):
    return [r for r in CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8")).results
            if r.status == "REVIEW_REQUIRED"]


def test_ai_adds_evidence_only_and_never_changes_status(tmp_path):
    run_dir = _review_run(tmp_path)
    before = [(r.fingerprint, r.status) for r in CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8")).results]
    rec = Recorder()
    u = run_image_ai(run_dir, _opts(tmp_path), provider=rec)
    after = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8")).results
    assert [(r.fingerprint, r.status) for r in after] == before
    assert rec.calls == len({r.fingerprint for r in _reviews(run_dir)}) > 0 and u["calls"] == rec.calls
    assert all(any(e.type == "AI_SUGGESTED" for e in r.evidence) for r in _reviews(run_dir))
    finalize_image_report(run_dir)
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "AI 추론(참고 — 판정 바꾸지 않음" in md and "실제 청구 금액 아님" in md


def test_cache_hits_on_same_input_and_invalidates_on_change(tmp_path):
    run_dir = _review_run(tmp_path)
    rec = Recorder()
    run_image_ai(run_dir, _opts(tmp_path), provider=rec)
    n = rec.calls
    u2 = run_image_ai(run_dir, _opts(tmp_path), provider=rec)  # 같은 이미지·같은 질문 → 호출 없음
    assert rec.calls == n and u2["cache_hits"] == n and u2["est_cost_krw"] == 0
    run2 = _review_run(tmp_path / "other", masks=[(60, 20, 10, 14)])  # 잘라낸 조각 안이 달라지면(가림) 키도 달라짐
    run_image_ai(run2, _opts(tmp_path), provider=rec)
    assert rec.calls > n


def test_max_calls_and_daily_cap(tmp_path):
    run_dir = _review_run(tmp_path)
    targets = plan_image_ai(run_dir, _opts(tmp_path))["targets"]
    assert targets >= 2
    rec = Recorder()
    u = run_image_ai(run_dir, _opts(tmp_path, max_calls=1), provider=rec)
    assert rec.calls == 1 and u["skipped_by_limit"] == targets - 1
    # 일일 상한: 이미 쓴 금액 + 1회 추정이 상한을 넘으면 호출 안 함(장부는 실행 간 누적)
    run2 = _review_run(tmp_path / "b")
    rec2 = Recorder()
    o2 = ImageAIOptions(cache_dir=tmp_path / "home" / "ai_cache2", daily_cap_krw=spent_today(_opts(tmp_path)) + 3.0)  # 장부는 같음
    u2 = run_image_ai(run2, o2, provider=rec2)
    assert rec2.calls == 1 and u2["skipped_by_daily_cap"] >= 1


def test_api_failure_keeps_rule_results(tmp_path):
    run_dir = _review_run(tmp_path)
    before = (run_dir / "checks.json").read_text(encoding="utf-8")
    u = run_image_ai(run_dir, _opts(tmp_path), provider=Recorder(fail=True))
    assert u["errors"] > 0 and not any(e.type == "AI_SUGGESTED" for r in _reviews(run_dir) for e in r.evidence)
    rep = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    assert [r.status for r in rep.results] == [r.status for r in CheckReport.model_validate_json(before).results]
    assert not list((tmp_path / "home" / "ai_cache").glob("*.json"))  # 실패는 캐시에 안 남김


def test_external_provider_requires_consent_and_key(tmp_path, monkeypatch):
    run_dir = _review_run(tmp_path)
    with pytest.raises(AIError, match="허용"):
        run_image_ai(run_dir, _opts(tmp_path, provider="gemini", model="m"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(AIError, match="환경변수"):
        run_image_ai(run_dir, _opts(tmp_path, provider="gemini", model="m", allow_external=True))


def _has_secret(png_bytes_or_path):
    im = Image.open(io.BytesIO(png_bytes_or_path) if isinstance(png_bytes_or_path, bytes) else png_bytes_or_path)
    a = np.asarray(im.convert("RGB")).astype(int)
    return bool((np.abs(a - SECRET).max(axis=2) < 30).any())


def test_masked_area_never_leaves_in_crops_or_display_images(tmp_path):
    run_dir = _review_run(tmp_path, masks=[(196, 16, 68, 22)])
    rec = Recorder()
    run_image_ai(run_dir, _opts(tmp_path), provider=rec)
    finalize_image_report(run_dir)
    assert rec.images and not any(_has_secret(p) for p in rec.images)
    for f in ("original.png", "baseline.png", "annotated.png", "comparison.png", "diff.png"):
        assert not _has_secret(run_dir / f), f
    assert _has_secret(next((run_dir / "input").glob("original*")))  # 원본은 손대지 않고 보존(로컬)


def test_crop_has_baseline_side_when_available(tmp_path):
    run_dir = _review_run(tmp_path)
    cap = Capture.model_validate_json((run_dir / "capture.json").read_text(encoding="utf-8"))
    r = _reviews(run_dir)[0]
    one = Image.open(io.BytesIO(make_crop(run_dir, cap, r)))
    (run_dir / "baseline.png").unlink()
    alone = Image.open(io.BytesIO(make_crop(run_dir, cap, r)))
    assert one.width > alone.width * 1.8


def test_builtin_mock_costs_nothing_and_skips_ledger(tmp_path):
    # 2026-12-11 실측: 내장 mock 호출이 일일 장부에 3원으로 기록됐음
    run_dir = _review_run(tmp_path)
    u = run_image_ai(run_dir, _opts(tmp_path))
    assert u["calls"] > 0 and u["est_cost_krw"] == 0 and spent_today(_opts(tmp_path)) == 0


def test_gemini_error_records_http_status_without_key():
    # 2026-12-11 실측: 실패가 'HTTPError'로만 남아 원인(429·503 등)을 알 수 없었음
    import urllib.error
    from autouiqa.ai.review import gemini_provider

    def post(url, headers, body):
        raise urllib.error.HTTPError(url, 503, "Service Unavailable key=SECRETKEY", {}, None)
    with pytest.raises(AIError) as ei:
        gemini_provider("m", "SECRETKEY", post=post)("p", b"png")
    assert "503" in str(ei.value) and "SECRETKEY" not in str(ei.value)
