"""오류 이미지 결함 리포트(report.md·Jira 형식) — Defect Image Analysis Phase 5. 합성 이미지 + 가짜 OCR."""

import json

from autouiqa.image_analysis import ImageJob, analyze_image
from autouiqa.collect.image import ImageMeta
from autouiqa.report.image_report import finalize_image_report
from test_image_analysis import _ocr, _screen, _snapshot

REQUIRED = ["결함 ID", "결함 제목", "결함 유형", "발생 화면", "테스트 환경", "사전 조건", "재현 절차", "실제 결과", "기대 결과",
            "결함 판단 근거", "관련 기획서 요구사항 ID", "관련 Figma Frame", "심각도 제안", "검증 방식", "원본 이미지",
            "오류 위치 표시 이미지", "확인 필요 사항"]


def _run(tmp_path, meta=None, design=True):
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (192, 57, 43))])
    job = ImageJob(image=err, design_snapshot=_snapshot(tmp_path) if design else None, figma_node="1:0" if design else None,
                   meta=meta or ImageMeta())
    run_dir, _ = analyze_image(job, tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)))
    finalize_image_report(run_dir)
    return run_dir


def test_image_defect_has_no_invented_browser_repro(tmp_path):
    # 2026-12-11 버그: 이미지 분석에도 브라우저용 재현 정보('Playwright 에뮬레이션 실행', 'http://image.invalid 접속')가 들어갔음
    run_dir = _run(tmp_path)
    d = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))["defects"]
    assert d and all(x["repro"] == [] for x in d)
    text = (run_dir / "report.html").read_text(encoding="utf-8") + (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Playwright" not in text and "image.invalid" not in text


def test_report_md_has_all_jira_fields_and_marks_unknown(tmp_path):
    run_dir = _run(tmp_path)
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    for f in REQUIRED:
        assert f"**{f}**" in md, f
    assert "OS: 미확인" in md and "재현 절차 입력 없음" in md and "사전 조건 입력 없음" in md
    assert "#3182F6" in md and "Figma" in md and "1:0" in md  # 기대 결과는 시안 값(출처 표시)
    assert "AI 추론: 사용 안 함" in md and "annotated.png" in md and "input/original.png" in md
    assert "제안" in md and "Jira에 등록하지 않았습니다" in md


def test_report_md_uses_given_steps_and_env(tmp_path):
    meta = ImageMeta(os="Android 14", device="Galaxy S23", app_version="1.2.0", preconditions="메뉴 4개 등록",
                     steps=["1. 앱 실행", "2) 메뉴 목록 진입"])
    run_dir = _run(tmp_path, meta)
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "OS: Android 14" in md and "기기: Galaxy S23" in md and "브라우저: 미확인" in md
    assert "메뉴 목록 진입" in md and "메뉴 4개 등록" in md
    d = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))["defects"]
    assert d[0]["repro"] == ["앱 실행", "메뉴 목록 진입"]


def test_no_reference_means_no_expected_invented(tmp_path):
    # 기준 자료 없이 깨진 문자만 → 기대 결과는 비워 둠
    err = _screen(tmp_path / "err.png", [(20, 20, 60, 14, (51, 61, 75))])
    run_dir, _ = analyze_image(ImageJob(image=err), tmp_path / "runs", _ocr(("결제 �� 완료", 20, 20, 60, 14)))
    finalize_image_report(run_dir)
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "기대 결과**: 기준 자료 없음" in md
    assert "이미지로 확인 불가" in md  # 검사 못 한 항목을 리포트에 남김


def test_blocked_input_report_md(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"no")
    run_dir, _ = analyze_image(ImageJob(image=bad), tmp_path / "runs", _ocr())
    finalize_image_report(run_dir)
    md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "BLOCKED" in md and "결함 0건" in md


def test_jira_export_for_image_run_has_no_emulation_claim(tmp_path):
    from autouiqa.export.jira import export_jira
    run_dir = _run(tmp_path, ImageMeta(os="iOS 18"))
    md, csv_path, n = export_jira(run_dir, tmp_path / "jira", {"FAIL", "REVIEW_REQUIRED"})
    text = md.read_text(encoding="utf-8")
    assert n >= 1 and "에뮬레이션" not in text and "OS: iOS 18" in text and "브라우저: 미확인" in text
    assert "annotated.png" in text and "input/original.png" in text and "재현 절차 입력 없음" in text
