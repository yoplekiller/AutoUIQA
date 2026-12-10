"""벤치마크 채점 로직 — capture·결과 JSON만으로(브라우저 없이)."""

from autouiqa.bench import INJECTIONS, TARGET, Score, clean_index, score_capture
from autouiqa.checks.rules import make
from tests.test_checks import _cap, _el

INJ = {i.name: i for i in INJECTIONS}


def _target(**kw):
    e = _el(0, "대상", x=10, y=10, w=100, h=20, **kw)
    e["testid"] = TARGET
    return e


def _res(cap, check_id, status, *, sel=None, bbox=None, msg="m", target="t"):
    r = make(check_id, "규칙", cap, "c", status, msg, target=target)
    return r.model_copy(update={"selector": sel, "bbox": bbox})


def test_detected_when_expected_check_points_at_target():
    cap = _cap([_target()])
    r = _res(cap, "TEXT-TRUNCATION", "FAIL", sel="div:nth-of-type(1)")
    sc = Score()
    score_capture(INJ["truncation"], cap, [r], clean_index([]), sc)
    assert (sc.applied, sc.detected, sc.side_effects) == (1, 1, 0)


def test_finding_elsewhere_is_miss_and_side_effect():
    cap = _cap([_target(), _el(1, "다른 곳", x=300, y=300)])
    from autouiqa.models import BBox
    r = _res(cap, "TEXT-TRUNCATION", "FAIL", sel="div:nth-of-type(2)", bbox=BBox(x=300, y=300, width=100, height=20))
    sc = Score()
    score_capture(INJ["truncation"], cap, [r], clean_index([]), sc)
    assert (sc.detected, sc.side_effects) == (0, 1) and sc.misses


def test_pass_in_clean_does_not_hide_new_fail():
    # 같은 대상이 정상 때 통과 → 주입 뒤 실패: 새 결과로 봐야 함(처음 채점 버그)
    cap = _cap([_target()])
    before = _res(cap, "LAYOUT-HSCROLL", "PASS", target="page")
    after = _res(cap, "LAYOUT-HSCROLL", "FAIL", target="page")
    sc = Score()
    score_capture(INJ["hscroll"], cap, [after], clean_index([before]), sc)
    assert sc.detected == 1


def test_preexisting_axe_result_with_changed_selector_not_counted():
    cap = _cap([_target()])
    old = _res(cap, "A11Y-AXE", "FAIL", msg="[color-contrast] 대비 3.51 · button", target="axe:a")
    new = _res(cap, "A11Y-AXE", "FAIL", msg="[color-contrast] 대비 3.51 · div:nth-child(2) > button", target="axe:b")
    hit = _res(cap, "A11Y-AXE", "FAIL", sel="div:nth-of-type(1)", msg="[button-name] 이름 없음", target="axe:c")
    sc = Score()
    score_capture(INJ["a11y-button-name"], cap, [new, hit], clean_index([old]), sc)
    assert (sc.detected, sc.side_effects) == (1, 0)


def test_not_applied_when_target_missing():
    cap = _cap([_el(0, "대상 없음")])
    sc = Score()
    score_capture(INJ["truncation"], cap, [], clean_index([]), sc)
    assert (sc.applied, sc.not_applied) == (0, 1)


def test_page_level_injection_needs_no_target():
    cap = _cap([])
    r = _res(cap, "RUNTIME-ERROR", "FAIL", target="page")
    sc = Score()
    score_capture(INJ["runtime-error"], cap, [r], clean_index([]), sc)
    assert sc.detected == 1
