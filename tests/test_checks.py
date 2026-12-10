"""규칙 검사 (Phase 1-3) — 손으로 만든 Capture JSON만 사용, 브라우저 없음."""

import copy

import pytest

from autouiqa.checks.engine import check_capture, dump_summary, group_failures
from autouiqa.checks.spec_text import extract_quotes
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture


def _cfg(tmp_path=None, spec=None, **over):
    data = {"name": "t", "base_url": "http://127.0.0.1:8000",
            "viewports": [{"name": "m", "width": 390, "height": 844, "is_mobile": True},
                          {"name": "d", "width": 1280, "height": 800}],
            "screens": [{"id": "home", "name": "홈", "url": "/", "spec_refs": ["3. 참여자 입력"]}]}
    if spec is not None:
        f = tmp_path / "spec.md"
        f.write_text(spec, encoding="utf-8")
        data["sources"] = {"spec_files": [str(f)]}
    data.update(over)
    return ProjectConfig.model_validate(data)


def _el(idx, text="", *, x=0, y=0, w=100, h=20, visible=True, tag="div", sw=None, cw=None, sh=None, ch=None,
        styles=None, image=None, form=None, name=None, role=None, double_space=False, testid=None, full_text=None):
    st = {"overflowX": "visible", "overflowY": "visible", "textOverflow": "clip", "objectFit": "fill"}
    st.update(styles or {})
    return {"idx": idx, "tag": tag, "role": role, "name": name, "text": text, "testid": testid, "id": None,
            "selector": f"{tag}:nth-of-type({idx + 1})", "bbox": {"x": x, "y": y, "width": w, "height": h},
            "visible": visible, "double_space": double_space, "full_text": full_text,
            "scroll": {"scrollWidth": sw if sw is not None else w, "clientWidth": cw if cw is not None else w,
                       "scrollHeight": sh if sh is not None else h, "clientHeight": ch if ch is not None else h},
            "styles": st, "image": image, "form": form}


def _cap(elements, *, vp="d", mobile=False, width=1280, scroll_width=None, client_width=None, console=None,
         page_errors=None, network=None, status="OK", masked=None):
    return Capture.model_validate({
        "screen_id": "home", "screen_name": "홈", "url": "http://127.0.0.1:8000/", "browser": "chromium",
        "platform": "test", "emulated": True,
        "viewport": {"name": vp, "width": width, "height": 800, "device_scale_factor": 1, "is_mobile": mobile},
        "status": status, "reason": None if status == "OK" else "시나리오 미지원", "screenshot": "home/x.png",
        "document": {"scroll_width": scroll_width or width, "scroll_height": 800, "client_width": client_width or width,
                     "inner_width": width, "inner_height": 800, "device_pixel_ratio": 1},
        "elements": elements, "console": console or [], "page_errors": page_errors or [], "network": network or [],
        "masked_regions": masked or [], "started_at": "t", "duration_sec": 0})


def _by(results, check_id):
    return [r for r in results if r.check_id == check_id]


def _status(results, check_id):
    return sorted(r.status for r in _by(results, check_id))


# ── 잘림 ──
def test_truncation_fail_and_intended_ellipsis_pass():
    cut = _el(0, "아주 긴 메뉴 이름", w=80, sw=200, cw=80, styles={"overflowX": "hidden"})
    ell = _el(1, "말줄임 문장", w=80, sw=200, cw=80, styles={"overflowX": "hidden", "textOverflow": "ellipsis"})
    vis = _el(2, "넘쳐도 보임", w=80, sw=200, cw=80)  # overflow visible → 잘림 아님(겹침은 다른 문제)
    rs = check_capture(_cap([cut, ell, vis]), _cfg(), "c.json")
    fails = [r for r in _by(rs, "TEXT-TRUNCATION") if r.status == "FAIL"]
    assert len(fails) == 1 and "아주 긴" in fails[0].message


def test_truncation_within_tolerance_and_inline_ignored():
    near = _el(0, "1px 차이", w=80, sw=81, cw=80, styles={"overflowX": "hidden"})
    inline = _el(1, "inline", w=80, sw=0, cw=0, ch=0, styles={"overflowX": "hidden"})
    assert _status(check_capture(_cap([near, inline]), _cfg(), "c"), "TEXT-TRUNCATION") == ["PASS"]


def test_vertical_clip_is_review_not_fail():
    el = _el(0, "여러 줄", h=40, sh=80, ch=40, styles={"overflowY": "hidden"})
    assert _status(check_capture(_cap([el]), _cfg(), "c"), "TEXT-TRUNCATION") == ["REVIEW_REQUIRED"]


# ── 레이아웃 ──
def test_offscreen_with_hscroll_is_fail():
    rs = check_capture(_cap([_el(0, "화면 밖", x=1300)], scroll_width=1400), _cfg(), "c")
    assert _status(rs, "LAYOUT-HSCROLL") == ["FAIL"] and _status(rs, "LAYOUT-OFFSCREEN") == ["FAIL"]


def test_offscreen_without_hscroll_is_review():  # 캐러셀·오프캔버스 메뉴일 수 있음
    rs = check_capture(_cap([_el(0, "다음 슬라이드", x=1300)]), _cfg(), "c")
    assert _status(rs, "LAYOUT-HSCROLL") == ["PASS"] and _status(rs, "LAYOUT-OFFSCREEN") == ["REVIEW_REQUIRED"]


def test_hidden_and_decorative_elements_not_checked_for_offscreen():
    rs = check_capture(_cap([_el(0, "숨김", x=1300, visible=False), _el(1, "", x=1300)]), _cfg(), "c")
    assert _status(rs, "LAYOUT-OFFSCREEN") == ["PASS"]


def test_mobile_without_meta_viewport():
    rs = check_capture(_cap([], vp="m", mobile=True, width=390, client_width=980, scroll_width=980), _cfg(), "c")
    assert _status(rs, "LAYOUT-MOBILE-VIEWPORT") == ["FAIL"]
    rs = check_capture(_cap([], vp="d"), _cfg(), "c")
    assert _status(rs, "LAYOUT-MOBILE-VIEWPORT") == ["NOT_APPLICABLE"]


def test_masked_region_is_skipped():
    el = _el(0, "12:34", x=1300)
    rs = check_capture(_cap([el], masked=[{"x": 1290, "y": 0, "width": 200, "height": 50}]), _cfg(), "c")
    assert _status(rs, "LAYOUT-OFFSCREEN") == ["PASS"]


# ── 깨진 문자 ──
def test_broken_characters():
    bad = [_el(0, "결제 완료\ufffd"), _el(1, "í•œêµ­ì–´"), _el(2, "Café résumé"), _el(3, "정상 문구")]
    fails = [r for r in _by(check_capture(_cap(bad), _cfg(), "c"), "TEXT-BROKEN-CHAR") if r.status == "FAIL"]
    assert sorted(r.selector for r in fails) == ["div:nth-of-type(1)", "div:nth-of-type(2)"]


def test_dictionary_exempts_and_double_space_is_review():
    cfg = _cfg(dictionary=["í•œêµ­ì–´"])
    rs = check_capture(_cap([_el(0, "í•œêµ­ì–´"), _el(1, "두  칸", double_space=True)]), cfg, "c")
    assert _status(rs, "TEXT-BROKEN-CHAR") == ["PASS"] and _status(rs, "TEXT-DOUBLE-SPACE") == ["REVIEW_REQUIRED"]


# ── 이미지 ──
def _img(nw=100, nh=100, alt="그림", has_alt=True, complete=True, src="http://127.0.0.1:8000/a.png"):
    return {"src": src, "has_alt_attr": has_alt, "alt": alt, "complete": complete,
            "natural_width": nw, "natural_height": nh}


def test_image_checks():
    els = [
        _el(0, tag="img", w=100, h=100, image=_img()),
        _el(1, tag="img", w=200, h=50, image=_img(src="http://127.0.0.1:8000/s.png")),  # 왜곡
        _el(2, tag="img", w=200, h=50, image=_img(src="http://127.0.0.1:8000/c.png"), styles={"objectFit": "cover"}),
        _el(3, tag="img", w=16, h=16, image=_img(nw=0, nh=0, has_alt=False, alt=None, src="http://127.0.0.1:8000/missing.png")),
        _el(4, tag="img", w=10, h=10, image=_img(alt="", src="http://127.0.0.1:8000/deco.png")),
        _el(5, tag="img", w=1, h=1, image=_img(src="https://tracker.example.net/p.gif", alt="")),
    ]
    net = [{"url": "http://127.0.0.1:8000/missing.png", "kind": "http_error", "status": 404, "resource_type": "image"},
           {"url": "https://tracker.example.net/p.gif", "kind": "blocked", "resource_type": "image"}]
    rs = check_capture(_cap(els, network=net), _cfg(), "c")
    load = {r.status: r for r in _by(rs, "IMAGE-LOAD")}
    assert set(load) == {"FAIL", "BLOCKED"} and "404" in load["FAIL"].message
    ratio = _by(rs, "IMAGE-RATIO")
    assert [r.status for r in ratio] == ["FAIL"] and "s.png" in ratio[0].selector + ratio[0].fingerprint + ratio[0].message or ratio[0].bbox.width == 200
    alt = sorted((r.status, r.bbox.width) for r in _by(rs, "IMAGE-ALT"))
    assert alt == [("FAIL", 16), ("REVIEW_REQUIRED", 1), ("REVIEW_REQUIRED", 10)]


def test_presentation_role_image_skips_alt_and_no_images_is_na():
    rs = check_capture(_cap([_el(0, tag="img", role="presentation", image=_img(alt=None, has_alt=False))]), _cfg(), "c")
    assert _status(rs, "IMAGE-ALT") == ["PASS"]
    assert _status(check_capture(_cap([]), _cfg(), "c"), "IMAGE-LOAD") == ["NOT_APPLICABLE"]


# ── 런타임 ──
def test_runtime_errors():
    rs = check_capture(_cap([], page_errors=["TypeError: x is undefined"],
                            console=[{"type": "error", "text": "경고성 오류"}],
                            network=[{"url": "http://127.0.0.1:8000/api", "kind": "http_error", "status": 500, "resource_type": "fetch"},
                                     {"url": "http://127.0.0.1:8000/api2", "kind": "http_error", "status": 404, "resource_type": "fetch"}]),
                       _cfg(), "c")
    assert _status(rs, "RUNTIME-ERROR") == ["FAIL", "FAIL", "REVIEW_REQUIRED", "REVIEW_REQUIRED"]


# ── 기획서 문구 ──
SPEC = """# 먹은만큼
## 2. 홈
- 버튼 "시작하기"
## 3. 참여자 입력
- 제목: "오늘 누가 같이 먹었나요?"
- 입력칸 안내 “이름을 입력해 주세요”
- 완료 버튼 "다음"
- 빈 상태: "아직 참여자가 없어요"
- 환영: "{이름}님 안녕하세요"
### 3-1. 오류
- 중복 시 "이미 있는 이름이에요"
## 4. 결과
- "정산 완료"
"""


def test_extract_quotes_only_from_referenced_section(tmp_path):
    f = tmp_path / "s.md"
    f.write_text(SPEC, encoding="utf-8")
    quotes, missing = extract_quotes([f], ["3. 참여자 입력", "9. 없는 절"])
    assert [q.text for q in quotes] == ["오늘 누가 같이 먹었나요?", "이름을 입력해 주세요", "다음",
                                        "아직 참여자가 없어요", "{이름}님 안녕하세요", "이미 있는 이름이에요"]
    assert missing == ["9. 없는 절"] and quotes[0].line == 5


def test_spec_text_statuses(tmp_path):
    els = [
        _el(0, "오늘 누가 같이 먹었나요 ?"),  # 근접(공백 하나 다름) → FAIL
        _el(1, tag="input", form={"placeholder": "이름을 입력해 주세요", "disabled": False}),
        _el(2, "다음", tag="button"),
        _el(3, "아직 참여자가 없어요", visible=False),  # 숨김 → REVIEW
        _el(4, "재민님 안녕하세요"),  # 변수 자리 → PASS
    ]
    rs = _by(check_capture(_cap(els), _cfg(tmp_path, SPEC), "c"), "SPEC-TEXT")
    got = {r.expected: r.status for r in rs}
    assert got == {"오늘 누가 같이 먹었나요?": "FAIL", "이름을 입력해 주세요": "PASS", "다음": "PASS",
                   "아직 참여자가 없어요": "REVIEW_REQUIRED", "{이름}님 안녕하세요": "PASS",
                   "이미 있는 이름이에요": "REVIEW_REQUIRED"}
    fail = next(r for r in rs if r.status == "FAIL")
    assert fail.actual == "오늘 누가 같이 먹었나요 ?"
    assert fail.evidence[0].type == "SPECIFICATION" and "3. 참여자 입력" in fail.evidence[0].ref


def test_short_quote_not_matched_as_substring(tmp_path):
    spec = "## 3. 참여자 입력\n- \"다음\"\n"
    rs = _by(check_capture(_cap([_el(0, "다음에 할게요")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"]


def test_long_quote_split_across_elements_passes(tmp_path):
    spec = "## 3. 참여자 입력\n- \"오늘 누가 같이 먹었나요?\"\n"
    rs = _by(check_capture(_cap([_el(0, "오늘 누가"), _el(1, "같이 먹었나요?")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    assert [r.status for r in rs] == ["PASS"] and rs[0].confidence == "medium"


def test_spec_text_not_applicable_without_sources(tmp_path):
    assert _status(check_capture(_cap([]), _cfg(), "c"), "SPEC-TEXT") == ["NOT_APPLICABLE"]


# ── 엔진 ──
def test_non_ok_capture_is_not_judged():
    rs = check_capture(_cap([], status="SKIPPED"), _cfg(), "c")
    assert [(r.check_id, r.status) for r in rs] == [("CAPTURE", "SKIPPED")]


def test_disabled_checks_by_group_or_id():
    cfg = _cfg(checks={"disabled": ["IMAGE", "LAYOUT-HSCROLL"]})
    ids = {r.check_id for r in check_capture(_cap([]), cfg, "c")}
    assert not ids & {"IMAGE-LOAD", "IMAGE-RATIO", "IMAGE-ALT", "LAYOUT-HSCROLL"} and "LAYOUT-OFFSCREEN" in ids


def test_same_defect_grouped_across_viewports():
    el = _el(0, "아주 긴 메뉴 이름", w=80, sw=200, cw=80, styles={"overflowX": "hidden"})
    rs = check_capture(_cap([el]), _cfg(), "a") + check_capture(_cap([copy.deepcopy(el)], vp="m", mobile=True, width=390), _cfg(), "b")
    groups = group_failures(rs)
    trunc = [g for g in groups.values() if g[0].check_id == "TEXT-TRUNCATION"]
    assert len(trunc) == 1 and len(trunc[0]) == 2


def test_every_result_has_rule_evidence():
    rs = check_capture(_cap([_el(0, "x", x=1300)], scroll_width=1400), _cfg(), "c")
    assert rs and all(any(e.type == "RULE" for e in r.evidence) and r.fingerprint for r in rs)


def test_quote_split_by_child_element_uses_full_text(tmp_path):
    spec = '## 3. 참여자 입력\n- "오늘 누가 같이 먹었나요?"\n'
    # <h1>오늘 누가 <b>같이</b> 먹었나요?</h1> → 부모 자기 글자는 "오늘 누가 먹었나요?"(근접이라 FAIL 오탐 위험)
    parent = _el(0, "오늘 누가 먹었나요?", full_text="오늘 누가 같이 먹었나요?")
    rs = _by(check_capture(_cap([parent, _el(1, "같이")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    assert [r.status for r in rs] == ["PASS"]


def test_svg_excluded_from_ratio_and_resource_console_not_duplicated():
    svg = _el(0, tag="img", w=200, h=50, image=_img(src="http://127.0.0.1:8000/a.svg"))
    rs = check_capture(_cap([svg], console=[{"type": "error", "text": "Failed to load resource: the server responded with a status of 404"}]), _cfg(), "c")
    assert _status(rs, "IMAGE-RATIO") == ["PASS"] and _status(rs, "RUNTIME-ERROR") == ["PASS"]


def test_layout_defect_grouped_across_viewport_widths():
    a = check_capture(_cap([_el(0, "화면 밖", x=2000)], scroll_width=2016), _cfg(), "a")
    b = check_capture(_cap([_el(0, "화면 밖", x=2000)], vp="m", mobile=True, width=390, scroll_width=2016), _cfg(), "b")
    groups = [g for g in group_failures(a + b).values() if g[0].check_id in ("LAYOUT-OFFSCREEN", "LAYOUT-HSCROLL")]
    assert len(groups) == 2 and all(len(g) == 2 for g in groups)


def test_placeholder_only_quote_is_not_checked(tmp_path):
    f = tmp_path / "s.md"
    f.write_text('## 2. 화면 흐름\n- 확인 다이얼로그 `"{이름}"님을 삭제할까요?`\n', encoding="utf-8")
    assert extract_quotes([f], ["화면 흐름"])[0] == []


def test_spec_quotes_selects_state_specific_quotes(tmp_path):
    screens = [{"id": "home", "name": "홈", "url": "/", "spec_refs": ["3. 참여자 입력"],
                "spec_quotes": ["이미 있는 이름이에요", "기획서에 없는 문구"]}]
    cfg = _cfg(tmp_path, SPEC, screens=screens)
    rs = _by(check_capture(_cap([_el(0, "이미 있는 이름이에요")]), cfg, "c"), "SPEC-TEXT")
    assert sorted((r.expected or "", r.status) for r in rs) == [("", "NOT_APPLICABLE"), ("이미 있는 이름이에요", "PASS")]


def test_long_quote_with_inner_quotes_is_one_quote(tmp_path):
    # 실제 기획서(개인정보처리방침 서문)에서 발견: 120자 제한 때문에 긴 문장이 빠지고 안쪽 “회사”·「법」 조각이 추출됨
    long = "(주)컬리(이하 “회사”)는 「개인정보 보호법」제30조에 따라 " + "이용자에게 절차 및 기준을 안내하고 " * 5 + "공개합니다."
    f = tmp_path / "s.md"
    f.write_text(f'## 3. 목차\n| 서문 | "{long}" |\n', encoding="utf-8")
    assert [q.text for q in extract_quotes([f], ["3. 목차"])[0]] == [long]


def test_one_literal_char_with_placeholder_is_kept(tmp_path):
    f = tmp_path / "s.md"
    f.write_text('## 2. 마이\n- "찜 {n}", "쿠폰 {n}", "{n}"\n', encoding="utf-8")
    assert [q.text for q in extract_quotes([f], ["2. 마이"])[0]] == ["찜 {n}", "쿠폰 {n}"]


def test_one_char_quote_kept_and_gap_between_quotes_not_extracted(tmp_path):
    # 실제 기획서에서 발견: 한 글자 "홈"을 못 읽고 따옴표 사이 틈 ", "을 문구로 뽑음
    f = tmp_path / "s.md"
    f.write_text('## 1. 홈\n| 탭 | "홈", "라운지", "검색" |\n', encoding="utf-8")
    assert [q.text for q in extract_quotes([f], ["1. 홈"])[0]] == ["홈", "라운지", "검색"]


def test_compatibility_chars_match_visually_same_text(tmp_path):
    # 실제 사이트(컬리 개인정보처리방침)에서 발견: 기획서 "(주)" ↔ 화면 "㈜"(한 글자) — 보기엔 같은데 FAIL
    spec = '## 3. 참여자 입력\n- "(주)컬리(이하 회사)는 안내합니다"\n'
    rs = _by(check_capture(_cap([_el(0, "㈜컬리(이하 회사)는 안내합니다")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    assert [r.status for r in rs] == ["PASS"]


def test_visually_hidden_skip_link_is_not_truncation():
    # 실제 사이트에서 발견: 화면 낭독기용 "콘텐츠로 건너뛰기"(1px 숨김 패턴)를 잘림으로 FAIL
    sr = _el(0, "콘텐츠로 건너뛰기", w=1, h=1, sw=12, cw=1, styles={"overflowX": "hidden", "position": "absolute"})
    rs = check_capture(_cap([sr]), _cfg(), "c")
    assert _status(rs, "TEXT-TRUNCATION") == ["PASS"]


def test_quote_inside_longer_word_is_not_split_match(tmp_path):
    # 에뮬레이터 설정 화면에서 발견: 기획서 "Notification"이 화면 "Notifications" 안에 들어 있어 PASS로 처리됨
    spec = '## 3. 참여자 입력\n- "Notification"\n'
    rs = _by(check_capture(_cap([_el(0, "Notifications"), _el(1, "Notification history")]), _cfg(tmp_path, spec), "c"),
             "SPEC-TEXT")
    assert [r.status for r in rs] != ["PASS"] and "여러 요소" not in rs[0].message


def test_quote_split_across_whole_sibling_elements_still_passes(tmp_path):
    spec = '## 3. 참여자 입력\n- "오늘 누가 같이 먹었나요?"\n'
    rs = _by(check_capture(_cap([_el(0, "오늘 누가"), _el(1, "같이 먹었나요?")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    assert [r.status for r in rs] == ["PASS"]


def test_quote_that_is_leading_part_of_sentence_passes_at_word_boundary(tmp_path):
    # 실사이트 회귀(컬리): 기획서가 긴 문장의 앞부분만 인용 — 단어 경계에서 끝나면 일치
    spec = '## 3. 참여자 입력\n- "③ 회사는 업무를 위탁하고 있으며,"\n- "참여자 이름"\n'
    rs = _by(check_capture(_cap([_el(0, "③ 회사는 업무를 위탁하고 있으며, 위탁 내용은 아래와 같습니다."),
                                 _el(1, "참여자 이름을 적어 주세요")]), _cfg(tmp_path, spec), "c"), "SPEC-TEXT")
    st = {r.expected: r.status for r in rs}
    assert st["③ 회사는 업무를 위탁하고 있으며,"] == "PASS"
    assert st["참여자 이름"] != "PASS"  # '이름을'의 일부 — 단어 중간에서 끊김
