"""Phase 5 연동 — AutoTC 요구사항 연결, DefectLens 형식·Jira 초안 내보내기. 브라우저·네트워크 없이."""

import csv
import hashlib
import json

import numpy as np
import pytest
from PIL import Image

from autouiqa.checks.engine import run_checks
from autouiqa.config import ProjectConfig
from autouiqa.export.defectlens import export_defectlens
from autouiqa.export.jira import export_jira
from autouiqa.report.build import build_report
from autouiqa.sources.autotc import AutoTCError, Requirement, link, load_requirements
from tests.test_checks import _cap, _el


def _autotc(tmp_path, name="tc_SPEC-X-01.json"):
    data = [{"key": "SPEC-X-01", "requirements": [
        {"requirement_id": "REQ-1", "source_id": "SPEC-X-01", "original_text": "입력란 위에 \"참여자 이름\" 라벨이 보인다."},
        {"requirement_id": "REQ-2", "source_id": "SPEC-X-01", "original_text": "상단에 찜 개수를 \"찜 {n}\" 형식으로 보여 준다."},
        {"requirement_id": "REQ-3", "source_id": "SPEC-X-01", "original_text": "정산 결과는 서버에 저장한다."}],
        "test_cases": [{"tc_id": "TC_001", "requirement_refs": ["REQ-1"]}, {"tc_id": "TC_002", "requirement_refs": ["REQ-1", "REQ-2"]}]}]
    p = tmp_path / name
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


# ── AutoTC 연결 ──
def test_load_requirements_with_tc_refs(tmp_path):
    reqs = {r.requirement_id: r for r in load_requirements([_autotc(tmp_path)])}
    assert reqs["REQ-1"].tc_ids == ["TC_001", "TC_002"] and reqs["REQ-3"].tc_ids == []


def test_link_exact_compat_and_placeholder():
    reqs = [Requirement("REQ-1", "S", "라벨 \"참여자 이름\" 표시"), Requirement("REQ-2", "S", "\"찜 {n}\" 형식"),
            Requirement("REQ-3", "S", "\"㈜컬리 안내\" 표시")]
    assert [r.requirement_id for r in link("참여자 이름", reqs)] == ["REQ-1"]
    assert [r.requirement_id for r in link("찜 {n}", reqs)] == ["REQ-2"]
    assert [r.requirement_id for r in link("(주)컬리 안내", reqs)] == ["REQ-3"]  # 보기엔 같은 호환 문자
    assert link("없는 문구", reqs) == [] and link("{n}", reqs) == []


def test_bad_autotc_file_errors(tmp_path):
    with pytest.raises(AutoTCError, match="없음"):
        load_requirements([tmp_path / "nope.json"])
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"test_cases": []}), encoding="utf-8")
    with pytest.raises(AutoTCError, match="requirements"):
        load_requirements([p])


# ── 끝까지: 검사 → 리포트 → 내보내기 ──
@pytest.fixture
def run(tmp_path):
    spec = tmp_path / "spec.md"
    spec.write_text('## 2. 참여자\n- "참여자 이름"\n- "정산 시작"\n', encoding="utf-8")
    cfg = ProjectConfig.model_validate({
        "name": "t", "base_url": "http://127.0.0.1:8000",
        "viewports": [{"name": "d", "width": 1280, "height": 800}],
        "screens": [{"id": "home", "name": "홈", "url": "/", "spec_refs": ["2. 참여자"]}],
        "sources": {"spec_files": [str(spec)], "autotc_results": [str(_autotc(tmp_path))]},
        "checks": {"disabled": ["A11Y", "RESPONSIVE"]},
    })
    rd = tmp_path / "run"
    (rd / "home").mkdir(parents=True)
    arr = np.full((800, 1280, 3), 255, dtype=np.uint8)
    Image.fromarray(arr).save(rd / "home" / "chromium_d.png")
    sha = hashlib.sha256((rd / "home" / "chromium_d.png").read_bytes()).hexdigest()
    cap = _cap([_el(0, "참여자 이룸", x=100, y=50, w=120, h=24)]).model_copy(update={
        "screenshot": "home/chromium_d.png", "screenshot_sha256": sha})
    (rd / "home" / "chromium_d.json").write_text(cap.model_dump_json(), encoding="utf-8")
    (rd / "run.json").write_text(json.dumps({"run_id": "R1", "project": "t", "config_sha256": "", "tool_version": "0",
                                             "started_at": "t", "duration_sec": 0, "captures": ["home/chromium_d.json"],
                                             "counts": {"OK": 1}}), encoding="utf-8")
    report = run_checks(cfg, rd)
    build_report(rd)
    return rd, report


def test_spec_results_carry_requirement_and_tc_ids(run):
    rd, report = run
    spec = {r.expected: r for r in report.results if r.check_id == "SPEC-TEXT"}
    assert spec["참여자 이름"].status == "FAIL"
    assert spec["참여자 이름"].requirement_ids == ["SPEC-X-01/REQ-1"]
    assert spec["참여자 이름"].tc_ids == ["SPEC-X-01/TC_001", "SPEC-X-01/TC_002"]
    assert spec["정산 시작"].requirement_ids == []  # 원문에 없는 문구는 연결 안 함(추측 없음)


def test_traceability_lists_unlinked_requirements_without_verdict(run):
    rd, report = run
    t = {x["requirement_id"]: x for x in report.traceability}
    assert t["SPEC-X-01/REQ-1"]["quotes"] == [{"quote": "참여자 이름", "counts": {"FAIL": 1}}]
    assert t["SPEC-X-01/REQ-3"]["quotes"] == []
    html = (rd / "report.html").read_text(encoding="utf-8")
    assert "AutoTC 요구사항 추적 — 3개 중 1개" in html and "화면 문구로 검증 안 함" in html
    d = json.loads((rd / "defects.json").read_text(encoding="utf-8"))["defects"]
    assert next(x for x in d if x["check_id"] == "SPEC-TEXT")["requirement_ids"] == ["SPEC-X-01/REQ-1"]


def test_defectlens_export_matches_format_and_keeps_original(run, tmp_path):
    rd, _ = run
    dirs = export_defectlens(rd, tmp_path / "dl", {"FAIL"})
    assert len(dirs) == 1
    d = dirs[0]
    assert sorted(p.name for p in d.iterdir()) == ["annotations.json", "edited.png", "meta.json", "original.png"]
    assert (d / "original.png").read_bytes() == (rd / "home" / "chromium_d.png").read_bytes()
    ann = json.loads((d / "annotations.json").read_text(encoding="utf-8"))
    assert ann[0]["kind"] == "rect" and (ann[0]["x"], ann[0]["y"], ann[0]["width"]) == (100, 50, 120)
    assert ann[0]["source"] == "rule" and "참여자 이름" in ann[0]["text"]
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["original"]["sha256"] == hashlib.sha256((d / "original.png").read_bytes()).hexdigest()
    assert meta["device"]["model"] is None and meta["autouiqa"]["emulated"] is True
    assert meta["autouiqa"]["requirement_ids"] == ["SPEC-X-01/REQ-1"]
    with Image.open(d / "edited.png") as im:
        assert im.getpixel((100, 60)) != (255, 255, 255)  # 박스가 그려짐


def test_defectlens_skips_changed_original(run, tmp_path):
    rd, _ = run
    Image.fromarray(np.zeros((800, 1280, 3), dtype=np.uint8)).save(rd / "home" / "chromium_d.png")
    assert export_defectlens(rd, tmp_path / "dl", {"FAIL"}) == []


def test_jira_drafts_markdown_and_csv(run, tmp_path):
    rd, _ = run
    md, csv_path, n = export_jira(rd, tmp_path / "jira", {"FAIL", "SOURCE_CONFLICT"})
    assert n >= 1
    text = md.read_text(encoding="utf-8")
    assert "Jira에 아무것도 보내지 않았습니다" in text and "SPEC-X-01/REQ-1" in text and "에뮬레이션" in text
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    assert rows[0]["Issue Type"] == "Bug" and rows[0]["Priority"] == "High" and "autouiqa" in rows[0]["Labels"]
    with pytest.raises(FileExistsError):
        export_jira(rd, tmp_path / "jira", {"FAIL"})


def test_jira_review_only_when_asked(run, tmp_path):
    rd, _ = run
    _, _, n_default = export_jira(rd, tmp_path / "a", {"FAIL", "SOURCE_CONFLICT"})
    _, _, n_all = export_jira(rd, tmp_path / "b", {"FAIL", "SOURCE_CONFLICT", "REVIEW_REQUIRED"})
    assert n_all > n_default  # "정산 시작" 없음 = 확인 필요는 기본 제외


def test_link_only_quoted_ui_text_not_plain_words():
    # 실제 AutoTC 결과로 확인 중 발견: "참여자 이름"이 평범한 문장("참여자 이름 입력 시 공백 제거")까지 연결됨
    reqs = [Requirement("REQ-2", "S", "\"참여자 이름\" 입력(placeholder \"ex)재민\")"),
            Requirement("REQ-3", "S", "참여자 이름 입력 시 앞뒤 공백을 제거한다."),
            Requirement("REQ-4", "S", "참여자가 2명 이상이면 “다음” 버튼 활성화"),
            Requirement("REQ-5", "S", "다음 화면으로 이동한다."),
            Requirement("REQ-6", "S", "공백만 입력 → \"이름을 입력해주세요.\"\")")]
    assert [r.requirement_id for r in link("참여자 이름", reqs)] == ["REQ-2"]
    assert [r.requirement_id for r in link("다음", reqs)] == ["REQ-4"]
    assert [r.requirement_id for r in link("이름을 입력해주세요.", reqs)] == ["REQ-6"]
    assert [r.requirement_id for r in link("ex)재민", reqs)] == ["REQ-2"]


def test_jira_summary_short_and_full_message_in_body(run, tmp_path):
    from autouiqa.export.jira import _summary
    d = {"screen_name": "메뉴", "title": "[color-contrast] 명도 대비 부족 — 엘리먼트가 3.03 (전경색 …) 의 불충분한 대비 · p"}
    assert _summary(d) == "[메뉴] [color-contrast] 명도 대비 부족"
    assert len(_summary({"screen_name": "x", "title": "가" * 300})) == 120
