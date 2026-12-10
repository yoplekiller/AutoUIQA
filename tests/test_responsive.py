"""반응형 검사 (Phase 3-2) — capture JSON만으로, 브라우저 없이."""

from autouiqa.checks.responsive import check_responsive
from tests.test_checks import _cap, _el


def _t(idx, text, x, y, w, h, *, rects=None, fixed=False, **kw):
    e = _el(idx, text, x=x, y=y, w=w, h=h, **kw)
    e["text_rects"] = rects if rects is not None else ([{"x": x, "y": y, "width": w, "height": h}] if text else [])
    e["fixed"] = fixed
    return e


def _btn(idx, name, x, y, w, h, *, inline=False, tag="button", ftype=None, fixed=False):
    e = _t(idx, "", x, y, w, h, tag=tag, role="button" if tag == "button" else ("link" if tag == "a" else None),
           name=name, fixed=fixed)
    e["inline_in_text"] = inline
    if tag in ("button", "input"):
        e["form"] = {"type": ftype, "placeholder": None, "disabled": False, "checked": None, "value_length": None}
    return e


def _run(els, **kw):
    return check_responsive(_cap(els, vp="m", width=390, mobile=True, **kw), None, "c")


def _of(rs, cid):
    return [r for r in rs if r.check_id == cid]


# ── 글자 겹침 ──
def test_overlapping_text_is_review_with_both_names():
    rs = _of(_run([_t(0, "주문 금액", 10, 10, 100, 20), _t(1, "배송비 무료", 60, 15, 100, 20)]), "LAYOUT-TEXT-OVERLAP")
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"]
    assert "주문 금액" in rs[0].message and "배송비 무료" in rs[0].message
    assert rs[0].bbox.x == 10 and rs[0].bbox.width == 150  # 두 요소를 함께 감싼 영역


def test_element_boxes_overlap_but_text_lines_do_not():
    # 줄 간격이 큰 두 문단 — 요소 박스는 겹치지만 글자 줄은 안 겹침
    a = _t(0, "첫 문단", 0, 0, 200, 40, rects=[{"x": 0, "y": 10, "width": 80, "height": 18}])
    b = _t(1, "둘째 문단", 0, 30, 200, 40, rects=[{"x": 0, "y": 42, "width": 90, "height": 18}])
    assert [r.status for r in _of(_run([a, b]), "LAYOUT-TEXT-OVERLAP")] == ["PASS"]


def test_touching_lines_not_overlap():
    a = _t(0, "왼쪽", 0, 0, 50, 20)
    b = _t(1, "오른쪽", 50, 0, 50, 20)  # 맞닿음
    c = _t(2, "살짝", 98, 0, 50, 20)  # 2px 스침 — 4px 미만
    assert [r.status for r in _of(_run([a, b, c]), "LAYOUT-TEXT-OVERLAP")] == ["PASS"]


def test_fixed_header_over_content_ignored():
    rs = _of(_run([_t(0, "고정 헤더", 0, 0, 390, 50, fixed=True), _t(1, "본문 제목", 0, 10, 200, 20)]),
             "LAYOUT-TEXT-OVERLAP")
    assert [r.status for r in rs] == ["PASS"]


def test_old_capture_without_text_rects_not_applicable():
    a = _el(0, "옛 수집", x=0, y=0, w=100, h=20)
    rs = _of(_run([a]), "LAYOUT-TEXT-OVERLAP")
    assert [r.status for r in rs] == ["NOT_APPLICABLE"]


def test_masked_overlap_ignored():
    els = [_t(0, "광고 문구", 10, 10, 100, 20), _t(1, "광고 가격", 20, 12, 100, 20)]
    rs = _of(_run(els, masked=[{"x": 0, "y": 0, "width": 200, "height": 50}]), "LAYOUT-TEXT-OVERLAP")
    assert [r.status for r in rs] == ["PASS"]


# ── 터치 영역 ──
def test_small_crowded_buttons_are_review():
    els = [_btn(0, "빼기", 10, 10, 16, 16), _btn(1, "더하기", 30, 10, 16, 16)]
    rs = _of(_run(els), "A11Y-TOUCH-TARGET")
    assert sorted(r.status for r in rs) == ["REVIEW_REQUIRED", "REVIEW_REQUIRED"]
    assert "16×16" in rs[0].message and rs[0].expected == "24×24px 이상"


def test_small_but_spaced_button_passes():
    els = [_btn(0, "닫기", 10, 10, 16, 16), _btn(1, "확인", 200, 10, 80, 40)]
    assert [r.status for r in _of(_run(els), "A11Y-TOUCH-TARGET")] == ["PASS"]


def test_inline_link_in_sentence_exempt():
    els = [_btn(0, "약관", 10, 10, 30, 18, tag="a", inline=True), _btn(1, "개인정보", 45, 10, 50, 18, tag="a", inline=True)]
    assert [r.status for r in _of(_run(els), "A11Y-TOUCH-TARGET")] == ["PASS"]


def test_labelled_checkbox_exempt_but_unlabelled_not():
    ok = _btn(0, "전체 동의", 10, 10, 13, 13, tag="input", ftype="checkbox")
    bad = _btn(1, None, 30, 10, 13, 13, tag="input", ftype="checkbox")
    rs = _of(_run([ok, bad]), "A11Y-TOUCH-TARGET")
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"] and rs[0].selector == "input:nth-of-type(2)"


def test_icon_inside_big_button_not_counted_as_neighbour():
    outer = _btn(0, "검색", 0, 0, 44, 44)
    inner = _btn(1, "검색 아이콘", 14, 14, 16, 16, tag="a")  # 큰 버튼 안 — 포함 관계는 이웃 아님
    assert [r.status for r in _of(_run([outer, inner]), "A11Y-TOUCH-TARGET")] == ["PASS"]


def test_hidden_input_ignored():
    els = [_btn(0, None, 0, 0, 2, 2, tag="input", ftype="hidden"), _btn(1, "확인", 3, 0, 80, 40)]
    assert [r.status for r in _of(_run(els), "A11Y-TOUCH-TARGET")] == ["PASS"]


def test_small_buttons_in_fixed_header_still_checked():
    # 실제 사이트 점검 중 발견: 고정 헤더 안의 작은 버튼이 겹침 예외(fixed)에 같이 빠져 터치 검사를 안 받음
    els = [_btn(0, "메뉴", 10, 10, 20, 20, fixed=True), _btn(1, "검색", 30, 10, 20, 20, fixed=True)]
    rs = _of(_run(els), "A11Y-TOUCH-TARGET")
    assert sorted(r.status for r in rs) == ["REVIEW_REQUIRED", "REVIEW_REQUIRED"]
