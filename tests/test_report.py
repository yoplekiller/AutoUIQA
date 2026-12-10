"""증빙 이미지·리포트 (Phase 1-4) — 합성 스크린샷 + 손으로 만든 결과. 브라우저 없음."""

import hashlib
import json

import pytest
from PIL import Image

from autouiqa.models import BBox, Capture, CheckReport, CheckResult, Evidence, RunManifest
from autouiqa.report.build import build_report
from autouiqa.report.evidence import make_evidence


def _write_run(tmp_path, *, dpr=1.0, results=None, shot_size=(400, 300)):
    run = tmp_path / "run"
    (run / "home").mkdir(parents=True)
    shot = run / "home" / "chromium_d.png"
    Image.new("RGB", shot_size, (255, 255, 255)).save(shot)
    digest = hashlib.sha256(shot.read_bytes()).hexdigest()
    cap = {"screen_id": "home", "screen_name": "홈 <b>", "url": "http://127.0.0.1:1/", "browser": "chromium",
           "browser_version": "145", "platform": "t", "emulated": True,
           "viewport": {"name": "d", "width": int(shot_size[0] / dpr), "height": 300, "device_scale_factor": dpr, "is_mobile": False},
           "status": "OK", "screenshot": "home/chromium_d.png", "screenshot_sha256": digest,
           "document": {"scroll_width": 400, "scroll_height": 300, "client_width": 400, "inner_width": 400,
                        "inner_height": 300, "device_pixel_ratio": dpr},
           "elements": [], "started_at": "t", "duration_sec": 0}
    (run / "home" / "chromium_d.json").write_text(json.dumps(cap, ensure_ascii=False), encoding="utf-8")
    (run / "run.json").write_text(RunManifest(run_id="r", project="p", config_sha256="x", tool_version="0",
                                              started_at="t", duration_sec=1, captures=["home/chromium_d.json"],
                                              counts={"OK": 1}).model_dump_json(), encoding="utf-8")
    rep = CheckReport(run_id="r", config_sha256="x", config_matches_run=True, tool_version="0", created_at="t",
                      disabled_checks=[], counts={}, results=results or [])
    (run / "checks.json").write_text(rep.model_dump_json(), encoding="utf-8")
    return run, shot, digest, Capture.model_validate(cap)


def _res(status="FAIL", bbox=(50, 40, 100, 20), fp="f1", vp="d", msg="잘림", **kw):
    return CheckResult(check_id="TEXT-TRUNCATION", rule="규칙", status=status, screen_id="home", browser="chromium",
                       viewport=vp, capture="home/chromium_d.json", bbox=BBox(x=bbox[0], y=bbox[1], width=bbox[2], height=bbox[3]) if bbox else None,
                       message=msg, fingerprint=fp, evidence=[Evidence(type="RULE", ref="TEXT-TRUNCATION", quote="규칙")], **kw)


def test_evidence_is_new_file_and_original_untouched(tmp_path):
    run, shot, digest, cap = _write_run(tmp_path)
    img = make_evidence(run, cap, _res(), "evidence/D-001.png")
    assert img.path == "evidence/D-001.png" and (run / img.path).exists()
    assert hashlib.sha256(shot.read_bytes()).hexdigest() == digest
    ev = Image.open(run / img.path).convert("RGB")
    assert ev.size == (min(400, 50 + 100 + 120), min(300, 40 + 20 + 120))  # 주변 120px 맥락, 원본 경계에서 자름
    assert ev.getpixel((50 - 1, 40 + 5)) == (220, 38, 38)  # FAIL 빨간 박스(박스는 요소 바깥쪽에)


def test_evidence_scaled_by_device_pixel_ratio(tmp_path):
    run, _, _, cap = _write_run(tmp_path, dpr=2.0, shot_size=(800, 600))
    img = make_evidence(run, cap, _res(status="REVIEW_REQUIRED", bbox=(100, 100, 50, 10)), "evidence/x.png")
    ev = Image.open(run / img.path).convert("RGB")
    # crop 시작 = (100-120)*2 → 0 으로 잘림, 박스 왼쪽 = 200 - 선 굵기(4)
    assert ev.getpixel((200 - 4, 200 + 5)) == (234, 140, 0)


def test_evidence_refused_when_original_changed(tmp_path):
    run, shot, _, cap = _write_run(tmp_path)
    Image.new("RGB", (400, 300), (0, 0, 0)).save(shot)
    img = make_evidence(run, cap, _res(), "evidence/x.png")
    assert img.path is None and "해시" in img.note and not (run / "evidence").exists()


def test_evidence_out_of_screenshot_or_no_bbox(tmp_path):
    run, _, _, cap = _write_run(tmp_path)
    assert "범위 밖" in make_evidence(run, cap, _res(bbox=(2000, 10, 16, 20)), "e/x.png").note
    assert "위치" in make_evidence(run, cap, _res(bbox=None), "e/y.png").note


def test_report_groups_escapes_and_orders(tmp_path):
    results = [
        _res(status="REVIEW_REQUIRED", fp="r1", msg="확인할 것"),
        _res(fp="f1", msg="<script>alert(1)</script> 잘림", actual="<img src=x onerror=alert(1)>"),
        _res(fp="f1", vp="d", msg="<script>alert(1)</script> 잘림"),
        _res(status="PASS", fp="p", msg="통과"),
    ]
    run, shot, digest, _ = _write_run(tmp_path, results=results)
    out, defects = build_report(run)
    assert [d.status for d in defects] == ["FAIL", "REVIEW_REQUIRED"] and [d.defect_id for d in defects] == ["D-001", "D-002"]
    assert len(defects[0].occurrences) == 2
    page = out.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "onerror=alert(1)>" not in page and "홈 &lt;b&gt;" in page
    assert "에뮬레이션" in page
    assert "<link" not in page and 'src="http' not in page  # 외부 리소스(CDN·폰트) 안 부름
    saved = json.loads((run / "defects.json").read_text(encoding="utf-8"))
    assert [d["defect_id"] for d in saved["defects"]] == ["D-001", "D-002"]
    assert hashlib.sha256(shot.read_bytes()).hexdigest() == digest


def test_report_without_defects(tmp_path):
    run, *_ = _write_run(tmp_path, results=[_res(status="PASS", fp="p")])
    out, defects = build_report(run)
    assert defects == [] and "결함·확인 필요 항목이 없습니다" in out.read_text(encoding="utf-8")


def test_report_requires_checks(tmp_path):
    run, *_ = _write_run(tmp_path)
    (run / "checks.json").unlink()
    with pytest.raises(FileNotFoundError):
        build_report(run)


def test_source_conflict_gets_its_own_card(tmp_path):
    results = [_res(status="REVIEW_REQUIRED", fp="r"), _res(status="SOURCE_CONFLICT", fp="c", msg="기획서와 디자인이 다름"),
               _res(fp="f")]
    run, *_ = _write_run(tmp_path, results=results)
    out, defects = build_report(run)
    assert [d.status for d in defects] == ["FAIL", "SOURCE_CONFLICT", "REVIEW_REQUIRED"]
    page = out.read_text(encoding="utf-8")
    assert 'data-status="SOURCE_CONFLICT"' in page and "근거 충돌 묶음" in page
