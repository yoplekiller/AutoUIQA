"""디자인 스냅샷·매핑·디자인 비교 (Phase 2) — Figma REST 모양의 손 JSON, 네트워크·브라우저 없음."""

import io
import json

import pytest

from autouiqa.checks.design import delta_e, map_nodes, parse_css_color
from autouiqa.checks.engine import check_capture
from autouiqa.config import ProjectConfig
from autouiqa.sources import design_snapshot as ds
from autouiqa.sources.design_snapshot import load_snapshot, snapshot_from_rest
from autouiqa.sources.figma_rest import FigmaError, fetch_snapshot, nodes_url
from test_checks import _by, _cap, _el


def _bb(x, y, w, h):
    return {"x": 1000 + x, "y": 500 + y, "width": w, "height": h}  # 캔버스상 프레임 위치(1000,500)


def _text(nid, name, chars, x, y, w=200, h=24, size=20, weight=700, color=(0.2, 0.2, 0.2), family="Pretendard", visible=True):
    return {"id": nid, "name": name, "type": "TEXT", "characters": chars, "visible": visible,
            "absoluteBoundingBox": _bb(x, y, w, h),
            "style": {"fontFamily": family, "fontSize": size, "fontWeight": weight, "lineHeightPx": size * 1.4,
                      "textAlignHorizontal": "LEFT"},
            "fills": [{"type": "SOLID", "color": {"r": color[0], "g": color[1], "b": color[2], "a": 1}}]}


REST = {
    "name": "먹은만큼", "version": "123456",
    "nodes": {"1:2": {"document": {
        "id": "1:2", "name": "참여자 등록", "type": "FRAME", "absoluteBoundingBox": _bb(0, 0, 390, 844),
        "children": [
            _text("1:3", "title", "오늘 누가 같이 먹었나요?", 24, 32),
            _text("1:4", "label", "참여자 이름", 24, 120, size=13, weight=400),
            {"id": "1:5", "name": "#add", "type": "INSTANCE", "absoluteBoundingBox": _bb(270, 150, 96, 56),
             "cornerRadius": 16, "fills": [{"type": "SOLID", "color": {"r": 0.88, "g": 0.4, "b": 0.0, "a": 1}}],
             "children": [_text("1:6", "label", "추가", 300, 165, size=17)]},
            _text("1:7", "cta", "다음", 24, 300),
            _text("1:8", "hidden", "숨은 레이어", 0, 0, visible=False),
            {"id": "1:9", "name": "Rectangle 3", "type": "RECTANGLE", "absoluteBoundingBox": _bb(0, 0, 390, 1),
             "fills": [{"type": "SOLID", "color": {"r": 0.9, "g": 0.9, "b": 0.9, "a": 1}}]},
        ]}}}}


@pytest.fixture
def snap_path(tmp_path):
    p = tmp_path / "design.json"
    p.write_text(snapshot_from_rest([("FILEKEY", REST)]).model_dump_json(), encoding="utf-8")
    return p


def test_snapshot_from_rest_relative_coords_and_styles(snap_path):
    snap = load_snapshot(snap_path)
    f = snap.frame("1-2")  # URL 표기(1-2)도 찾음
    assert (f.name, f.width, f.height, f.version) == ("참여자 등록", 390, 844, "123456")
    title = next(n for n in f.nodes if n.id == "1:3")
    assert (title.x, title.y, title.font_size, title.font_weight, title.color) == (24, 32, 20, 700, "#333333")
    assert "숨은 레이어" not in [n.text for n in f.nodes]  # 숨김 레이어 제외
    add = next(n for n in f.nodes if n.id == "1:5")
    assert add.color == "#E06600" and add.corner_radius == 16
    assert next(n for n in f.nodes if n.id == "1:6").path == "참여자 등록 / #add"


def _cfg(tmp_path, snap_path, spec=None, width=390):
    data = {"name": "t", "base_url": "http://127.0.0.1:8000",
            "viewports": [{"name": "m", "width": width, "height": 844, "is_mobile": True}],
            "screens": [{"id": "home", "name": "홈", "url": "/", "figma": {"file_key": "FILEKEY", "node_id": "1:2"},
                         "spec_refs": ["2. 화면"] if spec else []}],
            "sources": {"design_snapshot": str(snap_path)}}
    if spec:
        f = tmp_path / "spec.md"
        f.write_text(spec, encoding="utf-8")
        data["sources"]["spec_files"] = [str(f)]
    return ProjectConfig.model_validate(data)


def _st(**kw):
    base = {"fontSize": "20px", "fontWeight": "700", "fontFamily": "Pretendard, sans-serif", "color": "rgb(51, 51, 51)"}
    base.update(kw)
    return base


def _matching_els():
    return [
        _el(0, "오늘 누가 같이 먹었나요?", x=24, y=32, styles=_st()),
        _el(1, "참여자 이름", x=24, y=120, styles=_st(fontSize="13px", fontWeight="400")),
        _el(2, "추가", x=270, y=150, w=96, h=56, testid="add", tag="button",
            styles=_st(fontSize="17px", backgroundColor="rgb(224, 102, 0)")),
        _el(3, "다음", x=24, y=300, tag="button", styles=_st()),
    ]


def _cap390(els):
    return _cap(els, vp="m", mobile=True, width=390)


def test_matching_screen_passes(tmp_path, snap_path):
    rs = [r for r in check_capture(_cap390(_matching_els()), _cfg(tmp_path, snap_path), "c") if r.check_id.startswith("DESIGN")]
    assert {r.status for r in rs} == {"PASS"} and len(rs) == 5


def test_mapping_confidence(snap_path):
    frame = load_snapshot(snap_path).frame("1:2")
    els = _matching_els() + [_el(4, "다음", x=24, y=700)]  # '다음'이 둘 → 위치로 고른 low
    maps = {m.node.id: (m.confidence, m.el.idx if m.el else None) for m in map_nodes(frame, _cap390(els))}
    assert maps["1:5"] == ("high", 2) and maps["1:3"] == ("medium", 0) and maps["1:7"] == ("low", 3)
    assert "1:9" not in maps  # 이름 규칙 없는 도형은 매핑 안 함


def test_design_defects_detected(tmp_path, snap_path):
    els = _matching_els()
    els[0]["styles"] = _st(fontSize="18px", color="rgb(255, 0, 0)")  # 크기·색 다름
    els[1]["styles"] = _st(fontSize="13px", fontWeight="700")  # 굵기 다름
    els[2]["bbox"]["width"] = 80  # 버튼 너비
    els[2]["styles"] = _st(fontSize="17px", backgroundColor="rgb(0, 100, 255)")  # 버튼 배경
    rs = check_capture(_cap390(els), _cfg(tmp_path, snap_path), "c")
    fails = sorted((r.check_id, r.expected, r.actual) for r in rs if r.status == "FAIL")
    assert ("DESIGN-FONT", "20px", "18px") in fails and ("DESIGN-FONT", "400", "700") in fails
    assert ("DESIGN-COLOR", "#333333", "#FF0000") in fails and ("DESIGN-COLOR", "#E06600", "#0064FF") in fails
    assert ("DESIGN-SIZE", "96px", "80px") in fails
    assert all(any(e.type == "DESIGN" and "FILEKEY@123456" in e.ref for e in r.evidence) for r in rs if r.status == "FAIL")


def test_text_mismatch_via_testid_fails_and_missing_text_reviews(tmp_path, snap_path):
    els = _matching_els()
    els[2]["text"] = "등록"  # testid=add 버튼 글자가 디자인 '추가'와 다름 — 자식 TEXT 레이어는 이름 규칙 없음 → 글자로 매핑
    els = [e for e in els if e["text"] != "다음"]  # '다음' 빠짐
    rs = _by(check_capture(_cap390(els), _cfg(tmp_path, snap_path), "c"), "DESIGN-TEXT")
    got = {(r.expected, r.status) for r in rs}
    assert ("추가", "REVIEW_REQUIRED") in got and ("다음", "REVIEW_REQUIRED") in got
    assert not any(r.status == "FAIL" for r in rs)  # 글자 매핑이 안 되면 결함으로 단정하지 않음


def test_source_conflict_when_screen_follows_spec(tmp_path):
    import copy
    rest = copy.deepcopy(REST)
    cta = next(c for c in rest["nodes"]["1:2"]["document"]["children"] if c["id"] == "1:7")
    cta["name"] = "#next"  # 디자인 레이어 이름 규칙 → testid 매핑(high)
    snap = tmp_path / "d.json"
    snap.write_text(snapshot_from_rest([("FILEKEY", rest)]).model_dump_json(), encoding="utf-8")
    els = _matching_els()
    els[3]["text"], els[3]["testid"] = "다음 단계", "next"  # 화면은 기획서 문구, 디자인은 '다음'
    spec = '## 2. 화면\n- 버튼 "다음 단계"\n'
    rs = _by(check_capture(_cap390(els), _cfg(tmp_path, snap, spec), "c"), "DESIGN-TEXT")
    conflict = [r for r in rs if r.status == "SOURCE_CONFLICT"]
    assert len(conflict) == 1 and conflict[0].expected == "다음" and conflict[0].actual == "다음 단계"
    assert {e.type for e in conflict[0].evidence} >= {"DESIGN", "SPECIFICATION"}


def test_low_confidence_mapping_never_fails(tmp_path, snap_path):
    els = _matching_els()
    els[3]["text"] = "다음으로"  # 유사 글자로만 매핑(low)
    els[3]["styles"] = _st(fontSize="30px")
    rs = [r for r in check_capture(_cap390(els), _cfg(tmp_path, snap_path), "c") if r.check_id.startswith("DESIGN")]
    assert not any(r.status == "FAIL" for r in rs) and any(r.status == "REVIEW_REQUIRED" for r in rs)


def test_position_difference_is_review_only(tmp_path, snap_path):
    els = _matching_els()
    els[2]["bbox"]["y"] = 190  # 40px 아래
    rs = _by(check_capture(_cap390(els), _cfg(tmp_path, snap_path), "c"), "DESIGN-POSITION")
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"]


def test_not_applicable_cases(tmp_path, snap_path):
    rs = _by(check_capture(_cap(_matching_els(), width=1280), _cfg(tmp_path, snap_path, width=1280), "c"), "DESIGN-TEXT")
    assert rs[0].status == "NOT_APPLICABLE" and "390" in rs[0].message
    cfg = ProjectConfig.model_validate({"name": "t", "base_url": "http://127.0.0.1:8000",
                                        "screens": [{"id": "home", "name": "홈", "url": "/"}]})
    assert _by(check_capture(_cap390([]), cfg, "c"), "DESIGN-TEXT")[0].status == "NOT_APPLICABLE"


def test_color_helpers():
    assert parse_css_color("rgba(10, 20, 30, 0.5)") == (10, 20, 30, 0.5)
    assert parse_css_color("rgb(10 20 30 / 50%)") == (10, 20, 30, 0.5)
    assert parse_css_color("#FF000080")[3] == pytest.approx(0.5, abs=0.01)
    assert delta_e((51, 51, 51), (51, 51, 51)) == 0
    assert delta_e((51, 51, 51), (53, 51, 51)) < 2 < delta_e((51, 51, 51), (255, 0, 0))


def test_figma_rest_requires_env_token_and_builds_url(monkeypatch, tmp_path, snap_path):
    assert nodes_url("AbC", ["1-2", "3:4"], "99") == "https://api.figma.com/v1/files/AbC/nodes?ids=1%3A2%2C3%3A4&version=99"
    cfg = _cfg(tmp_path, snap_path)
    monkeypatch.delenv("FIGMA_TOKEN", raising=False)
    with pytest.raises(FigmaError, match="FIGMA_TOKEN"):
        fetch_snapshot(cfg)
    monkeypatch.setenv("FIGMA_TOKEN", "figd_test")
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        seen["token"], seen["url"], seen["method"] = req.get_header("X-figma-token"), req.full_url, req.get_method()
        return Resp(json.dumps(REST).encode())

    snap = fetch_snapshot(cfg, opener=opener)
    assert snap.frame("1:2") and seen["method"] == "GET" and seen["token"] == "figd_test"
    assert "figd_test" not in snap.model_dump_json()


def test_snapshot_module_has_no_network():
    assert "urllib" not in open(ds.__file__, encoding="utf-8").read()


def _with_baseline(tmp_path, snap_path, base_els):
    cfg = _cfg(tmp_path, snap_path)
    base = tmp_path / "base"
    cfg = cfg.model_copy(update={"sources": cfg.sources.model_copy(update={"baseline_dir": base})})
    stem = base / "home" / "chromium_m"
    stem.parent.mkdir(parents=True)
    stem.with_suffix(".capture.json").write_text(_cap390(base_els).model_dump_json(), encoding="utf-8")
    return cfg


def test_design_difference_known_at_baseline_is_review_and_new_one_fails(tmp_path, snap_path):
    # 2026-12-11 먹은만큼: 시안이 오래돼 정상 앱도 시안 대비 FAIL 27 — 기준 승인 때부터 있던 차이는 '알려진 차이'로
    old = _matching_els()
    old[0]["styles"] = _st(color="rgb(51, 61, 75)")  # 승인 때부터 시안(#333333)과 다른 색
    cfg = _with_baseline(tmp_path, snap_path, old)
    same = [r for r in check_capture(_cap390(old), cfg, "c") if r.check_id == "DESIGN-COLOR" and r.status != "PASS"]
    assert [r.status for r in same] == ["REVIEW_REQUIRED"] and "기준 화면 승인 때부터" in same[0].message
    now = _matching_els()
    now[0]["styles"] = _st(color="rgb(225, 29, 72)")  # 이번에 다른 색으로 바뀜
    now[1]["styles"] = _st(fontSize="13px", fontWeight="700")  # 기준 때는 없던 차이
    rs = [r for r in check_capture(_cap390(now), cfg, "c") if r.status == "FAIL"]
    col = next(r for r in rs if r.check_id == "DESIGN-COLOR")
    assert "기준 화면 때 #333D4B" in col.message
    assert any(r.check_id == "DESIGN-FONT" and "기준 화면엔 없던 차이" in r.message for r in rs)


def test_no_baseline_capture_keeps_plain_design_result(tmp_path, snap_path):
    els = _matching_els()
    els[0]["styles"] = _st(color="rgb(255, 0, 0)")
    cfg = _cfg(tmp_path, snap_path)
    cfg = cfg.model_copy(update={"sources": cfg.sources.model_copy(update={"baseline_dir": tmp_path / "none"})})
    col = next(r for r in check_capture(_cap390(els), cfg, "c") if r.check_id == "DESIGN-COLOR" and r.status == "FAIL")
    assert "기준" not in col.message


def _input_snapshot(tmp_path):
    from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, DesignSnapshot
    def t(i, text, x, y, size, color):
        return DesignNode(id=f"9:{i}", name=text, type="TEXT", path="", x=x, y=y, width=60, height=20, text=text,
                          font_size=size, color=color)
    fr = DesignFrame(file_key="FILEKEY", node_id="1:2", name="입력", width=390, height=844, nodes=[
        t(1, "ex)재민", 61, 164, 17, "#8B95A1"),   # 입력칸 안 안내 문구(placeholder)
        t(2, "재민", 66, 164, 17, "#333D4B"),      # 입력칸 안 입력값(수집 안 함 — 개인정보)
        t(3, "재민", 28, 269, 16, "#212529")])     # 아래 목록의 참여자
    p = tmp_path / "input.json"
    p.write_text(DesignSnapshot(source="manual", created_at="t", frames=[fr]).model_dump_json(), encoding="utf-8")
    return p


def test_input_placeholder_and_value_are_not_mismatched(tmp_path):
    # 2026-12-11 먹은만큼 최신 시안: 입력칸의 '재민'이 아래 목록 '재민'에 잘못 매핑돼 크기·색 FAIL, placeholder는 '화면에 없음'
    els = [_el(0, "", x=61, y=165, w=134, h=26, tag="input", role="textbox",
               form={"type": "text", "placeholder": "ex)재민", "disabled": False, "checked": None, "value_length": 2},
               styles=_st(fontSize="17px", fontWeight="400", color="rgb(51, 61, 75)")),
           _el(1, "재민", x=28, y=268, w=29, h=24, styles=_st(fontSize="16px", fontWeight="400", color="rgb(33, 37, 41)"))]
    rs = [r for r in check_capture(_cap390(els), _cfg(tmp_path, _input_snapshot(tmp_path)), "c")
          if r.check_id.startswith("DESIGN") and r.status != "PASS"]
    assert rs == [], [r.message for r in rs]


def _repeat_snapshot(tmp_path, n_design=4):
    from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, DesignSnapshot
    nodes = [DesignNode(id=f"7:{i}", name="수정", type="TEXT", path="", x=290, y=112 + 108 * i, width=21, height=11,
                        text="수정", font_size=13, color="#3182F6") for i in range(n_design)]
    fr = DesignFrame(file_key="FILEKEY", node_id="1:2", name="메뉴 목록", width=390, height=844, nodes=nodes)
    p = tmp_path / "rep.json"
    p.write_text(DesignSnapshot(source="manual", created_at="t", frames=[fr]).model_dump_json(), encoding="utf-8")
    return p


def _repeat_els(color="rgb(49, 130, 246)", n=4):
    return [_el(i, "수정", x=290, y=112 + 108 * i, w=21, h=11, tag="button",
                styles=_st(fontSize="13px", fontWeight="700", color=color)) for i in range(n)]


def test_repeated_text_paired_by_order_when_counts_match(tmp_path):
    # 2026-12-11 먹은만큼 메뉴 목록: '수정' 4개가 시안에도 4개 → 순서대로 짝(medium), 색이 바뀌면 FAIL로 잡혀야 함(전엔 low라 REVIEW만)
    snap = _repeat_snapshot(tmp_path)
    frame = load_snapshot(snap).frame("1:2")
    maps = [(m.node.id, m.confidence, m.el.idx) for m in map_nodes(frame, _cap390(_repeat_els()))]
    assert maps == [(f"7:{i}", "medium", i) for i in range(4)]
    rs = _by(check_capture(_cap390(_repeat_els(color="rgb(192, 57, 43)")), _cfg(tmp_path, snap), "c"), "DESIGN-COLOR")
    assert [r.status for r in rs].count("FAIL") == 4


def test_repeated_text_with_count_mismatch_stays_low(tmp_path):
    # 화면에 하나 더 있거나 빠지면 어느 것끼리 짝인지 모름 → 예전처럼 가까운 위치(low), FAIL 금지
    snap = _repeat_snapshot(tmp_path, n_design=3)
    frame = load_snapshot(snap).frame("1:2")
    assert {m.confidence for m in map_nodes(frame, _cap390(_repeat_els()))} == {"low"}
    rs = _by(check_capture(_cap390(_repeat_els(color="rgb(192, 57, 43)")), _cfg(tmp_path, snap), "c"), "DESIGN-COLOR")
    assert rs and not any(r.status == "FAIL" for r in rs)
