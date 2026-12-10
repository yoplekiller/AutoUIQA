"""접근성 판정 (Phase 3-3) — axe 결과 JSON만으로, 브라우저 없이."""

import hashlib

from autouiqa.checks.a11y import check_axe
from autouiqa.collect.axe import AXE_SHA256, VENDOR
from autouiqa.models import AxeResult
from tests.test_checks import _cap, _cfg


def _rule(rid, impact="serious", nodes=1, total=None, bbox=(10, 10, 50, 20)):
    return {"id": rid, "impact": impact, "help": f"{rid} 도움말", "help_url": f"https://dequeuniversity.com/rules/axe/4.14/{rid}",
            "tags": ["wcag2a", "wcag412", "cat.name-role-value"], "total_nodes": total or nodes,
            "nodes": [{"target": f"#n{i}", "html": f"<button id=n{i}></button>", "summary": "다음 중 하나를 수정하세요:\n  요소에 이름이 없음",
                       "bbox": {"x": bbox[0] + i * 60, "y": bbox[1], "width": bbox[2], "height": bbox[3]}} for i in range(nodes)]}


def _axe(violations=(), incomplete=(), error=None):
    return {"version": "4.14.1", "violations": list(violations), "incomplete": list(incomplete), "error": error}


def _run(axe, cfg=None, masked=None):
    cap = _cap([], masked=masked).model_copy(update={"axe": AxeResult.model_validate(axe) if axe else None})
    return check_axe(cap, cfg or _cfg(), "c")


def test_vendored_axe_file_matches_recorded_hash():
    assert hashlib.sha256((VENDOR / "axe.min.js").read_bytes()).hexdigest() == AXE_SHA256
    assert (VENDOR / "LICENSE").exists()  # MPL-2.0 원문 동봉


def test_no_axe_result_is_not_applicable():
    assert [r.status for r in _run(None)] == ["NOT_APPLICABLE"]


def test_axe_error_is_not_applicable_with_reason():
    rs = _run(_axe(error="axe 실행 실패: TimeoutError"))
    assert rs[0].status == "NOT_APPLICABLE" and "TimeoutError" in rs[0].message


def test_clean_page_passes():
    assert [r.status for r in _run(_axe())] == ["PASS"]


def test_violation_is_fail_per_node_with_rule_evidence():
    rs = _run(_axe([_rule("button-name", nodes=2)]))
    assert [r.status for r in rs] == ["FAIL", "FAIL"]
    r = rs[0]
    assert r.severity == "high" and r.selector == "#n0" and r.bbox.x == 10
    assert "[button-name]" in r.message and "요소에 이름이 없음" in r.message
    assert any(e.ref.endswith("/button-name") and "wcag2a" in e.quote for e in r.evidence)


def test_incomplete_is_review_low_confidence():
    rs = _run(_axe(incomplete=[_rule("color-contrast", impact="serious")]))
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"] and rs[0].confidence == "low"


def test_impact_maps_to_severity():
    rs = _run(_axe([_rule("a", "minor"), _rule("b", "moderate"), _rule("c", "critical")]))
    assert [r.severity for r in rs] == ["low", "medium", "high"]


def test_rule_disabled_in_config_is_skipped():
    cfg = _cfg(checks={"axe_disabled_rules": ["color-contrast"]})
    assert [r.status for r in _run(_axe([_rule("color-contrast")]), cfg)] == ["PASS"]


def test_image_alt_left_to_own_check_unless_own_check_off():
    assert [r.status for r in _run(_axe([_rule("image-alt")]))] == ["PASS"]  # IMAGE-ALT가 이미 봄 — 두 번 안 셈
    cfg = _cfg(checks={"disabled": ["IMAGE"]})
    assert [r.status for r in _run(_axe([_rule("image-alt")]), cfg)] == ["FAIL"]


def test_masked_nodes_skipped():
    rs = _run(_axe([_rule("button-name", nodes=2)]), masked=[{"x": 0, "y": 0, "width": 65, "height": 50}])
    assert [r.selector for r in rs] == ["#n1"]


def test_more_nodes_than_kept_noted():
    rs = _run(_axe([_rule("link-name", nodes=2, total=35)]))
    assert len(rs) == 3 and "35개 중 2개" in rs[-1].message
