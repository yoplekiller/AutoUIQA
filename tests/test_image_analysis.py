"""Defect Image Analysis — 합성 이미지 + 가짜 OCR(JSON). 네트워크·브라우저·Windows OCR 없이."""

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from autouiqa.cli import main
from autouiqa.collect.image import (ImageInputError, estimate_colors, snap_spacing, validate_image)
from autouiqa.image_analysis import ImageJob, analyze_image, figma_node_from
from autouiqa.ocr import OcrLine, OcrWord
from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, DesignSnapshot

BG, INK = (255, 255, 255), (51, 61, 75)


def _screen(path: Path, blocks, size=(360, 200), bg=BG, scale=1):
    """blocks: [(x, y, w, h, color)] — 글자 대신 색 상자(색 추정·픽셀 비교에는 같은 효과)."""
    im = Image.new("RGB", (size[0] * scale, size[1] * scale), bg)
    d = ImageDraw.Draw(im)
    for x, y, w, h, c in blocks:
        d.rectangle([x * scale, y * scale, (x + w) * scale - 1, (y + h) * scale - 1], fill=c)
    im.save(path)
    return path


def _ocr(*lines):
    """lines: (text, x, y, w, h) — 원본 이미지 px."""
    return lambda _p: [OcrLine(t, [OcrWord(t, x, y, w, h)]) for t, x, y, w, h in lines]


def _codes(report, status=None):
    return [(r.check_id, r.status) for r in report.results if status is None or r.status == status]


# ── 입력 파일 검사 ──
def test_invalid_files_are_blocked(tmp_path):
    good = _screen(tmp_path / "ok.png", [])
    assert validate_image(good) == "PNG"
    cases = {
        "missing.png": None,
        "empty.png": b"",
        "notimage.png": b"hello world, not an image",
        "doc.gif": b"GIF89a....",
    }
    for name, data in cases.items():
        p = tmp_path / name
        if data is not None:
            p.write_bytes(data)
        with pytest.raises(ImageInputError):
            validate_image(p)
    jpg_named = tmp_path / "png_content.jpg"
    jpg_named.write_bytes(good.read_bytes())
    with pytest.raises(ImageInputError, match="확장자"):
        validate_image(jpg_named)
    cut = tmp_path / "truncated.png"
    cut.write_bytes(good.read_bytes()[:200])
    with pytest.raises(ImageInputError, match="손상"):
        validate_image(cut)
    tiny = _screen(tmp_path / "tiny.png", [], size=(20, 20))
    with pytest.raises(ImageInputError, match="크기"):
        validate_image(tiny)


def test_corrupt_image_gives_blocked_report_and_no_guessing(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
    called = []
    run_dir, rep = analyze_image(ImageJob(image=bad), tmp_path / "runs", lambda p: called.append(p) or [])
    assert _codes(rep) == [("CAPTURE", "BLOCKED")] and called == []  # OCR도 돌리지 않음
    assert not (run_dir / "original.png").exists()


# ── 작은 도우미 ──
def test_figma_node_and_spacing_snap():
    assert figma_node_from("https://www.figma.com/design/KEY/x?node-id=8-162&t=a") == "8:162"
    assert figma_node_from("8:162") == "8:162" and figma_node_from(None) is None
    assert snap_spacing("참여자3명", ["참여자 3명"]) == "참여자 3명"
    assert snap_spacing("재민 • 지영", ["재민 · 지영"]) == "재민 · 지영"  # OCR이 가운데 점을 다른 점으로 읽음
    assert snap_spacing("자민", ["재민"]) == "자민"  # 글자가 다르면 그대로(오독을 숨기지 않음)


def test_estimate_colors_ignores_antialiased_edge(tmp_path):
    import numpy as np
    im = Image.new("RGB", (40, 20), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([10, 5, 29, 14], fill=(160, 166, 175))  # 가장자리 번짐 색
    d.rectangle([12, 7, 27, 12], fill=INK)
    fg, bg = estimate_colors(np.asarray(im), (8, 3, 32, 17))
    assert fg == INK and bg == BG


# ── 입력 조합 ──
def test_image_only_never_confirms_and_lists_what_cannot_be_checked(tmp_path):
    img = _screen(tmp_path / "err.png", [(20, 20, 60, 14, INK)])
    run_dir, rep = analyze_image(ImageJob(image=img), tmp_path / "runs", _ocr(("다옴", 20, 20, 60, 14)))
    assert not _codes(rep, "FAIL")
    na = {c for c, s in _codes(rep, "NOT_APPLICABLE")}
    assert {"A11Y-AXE", "RUNTIME-ERROR", "A11Y-TOUCH-TARGET", "VISUAL-DIFF", "SPEC-TEXT", "DESIGN-TEXT"} <= na
    assert ("RUNTIME-ERROR", "PASS") not in _codes(rep)  # 볼 수 없는 것을 통과로 두지 않음
    # 원본은 바이트 그대로 보존, 처리용 PNG는 별도
    assert (run_dir / "input" / "err.png").exists() is False and (run_dir / "input" / "original.png").read_bytes() == img.read_bytes()
    meta = json.loads((run_dir / "image_meta.json").read_text(encoding="utf-8"))
    assert meta["meta"]["os"] is None  # 환경 정보는 입력이 없으면 비움(추측 안 함)


def test_baseline_with_only_scale_difference_is_not_a_defect(tmp_path):
    blocks = [(20, 20, 60, 14, INK), (20, 60, 100, 30, (49, 130, 246))]
    err = _screen(tmp_path / "err.png", blocks, scale=3)  # 같은 화면을 3배로 캡처
    base = _screen(tmp_path / "base.png", blocks, scale=1)
    _, rep = analyze_image(ImageJob(image=err, baseline=base, css_width=360), tmp_path / "runs", _ocr())
    vis = [r for r in rep.results if r.check_id == "VISUAL-DIFF"]
    assert [r.status for r in vis] == ["PASS"] and "작은 쪽 크기로 맞춰" in vis[0].message


def test_baseline_with_different_aspect_is_blocked(tmp_path):
    err = _screen(tmp_path / "err.png", [], size=(360, 200))
    base = _screen(tmp_path / "base.png", [], size=(360, 640))
    _, rep = analyze_image(ImageJob(image=err, baseline=base), tmp_path / "runs", _ocr())
    assert ("VISUAL-DIFF", "BLOCKED") in _codes(rep)


def test_baseline_diff_reports_text_and_color_change(tmp_path):
    base = _screen(tmp_path / "base.png", [(20, 20, 60, 14, INK), (200, 20, 40, 14, (49, 130, 246))])
    err = _screen(tmp_path / "err.png", [(20, 20, 70, 14, INK), (200, 20, 40, 14, (192, 57, 43))])
    _, rep = analyze_image(ImageJob(image=err, baseline=base), tmp_path / "runs",
                           _ocr(("다음 단계", 20, 20, 70, 14), ("수정", 200, 20, 40, 14)),
                           baseline_ocr=_ocr(("다음", 20, 20, 60, 14), ("수정", 200, 20, 40, 14)))
    msgs = [r.message for r in rep.results if r.check_id == "VISUAL-DIFF" and r.status == "REVIEW_REQUIRED"]
    assert any("'다음' → '다음 단계'" in m for m in msgs)
    assert any("#3182F6 → #C0392B" in m for m in msgs)


# ── 기획서: OCR 오독은 확정하지 않음 ──
SPEC = "## 2. 화면\n- 버튼 \"메뉴 입력 시작\"\n"


def test_spec_mismatch_from_ocr_alone_is_review_not_fail(tmp_path):
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    img = _screen(tmp_path / "err.png", [(20, 20, 40, 14, INK)])
    _, rep = analyze_image(ImageJob(image=img, spec_files=[spec], spec_refs=["2. 화면"]), tmp_path / "runs",
                           _ocr(("메뉴 입럭 시작", 20, 20, 40, 14)))
    spec_rs = [r for r in rep.results if r.check_id == "SPEC-TEXT"]
    assert [r.status for r in spec_rs] == ["REVIEW_REQUIRED"] and "오독" in spec_rs[0].message


def test_spec_mismatch_confirmed_by_baseline_pixels_and_ocr_is_fail(tmp_path):
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    base = _screen(tmp_path / "base.png", [(20, 20, 40, 14, INK)])
    err = _screen(tmp_path / "err.png", [(20, 20, 46, 14, INK)])  # 그 자리 픽셀이 실제로 바뀜
    _, rep = analyze_image(ImageJob(image=err, baseline=base, spec_files=[spec], spec_refs=["2. 화면"]),
                           tmp_path / "runs", _ocr(("메뉴 입럭 시작", 20, 20, 46, 14)),
                           baseline_ocr=_ocr(("메뉴 입력 시작", 20, 20, 40, 14)))
    spec_rs = [r for r in rep.results if r.check_id == "SPEC-TEXT"]
    assert [r.status for r in spec_rs] == ["FAIL"] and "정상 이미지의 같은 자리는 '메뉴 입력 시작'" in spec_rs[0].message


def test_same_pixels_as_baseline_never_fail_even_if_ocr_differs(tmp_path):
    # 정상·오류 이미지가 같은데 OCR만 다르게 읽음(오독) → 확정 금지
    spec = tmp_path / "spec.md"
    spec.write_text(SPEC, encoding="utf-8")
    blocks = [(20, 20, 40, 14, INK)]
    err, base = _screen(tmp_path / "err.png", blocks), _screen(tmp_path / "base.png", blocks)
    _, rep = analyze_image(ImageJob(image=err, baseline=base, spec_files=[spec], spec_refs=["2. 화면"]),
                           tmp_path / "runs", _ocr(("메뉴 입럭 시작", 20, 20, 40, 14)),
                           baseline_ocr=_ocr(("메뉴 입력 시작", 20, 20, 40, 14)))
    assert ("SPEC-TEXT", "REVIEW_REQUIRED") in _codes(rep) and ("SPEC-TEXT", "FAIL") not in _codes(rep)


# ── Figma: 색, 알려진 차이, 읽을 수 없는 기호 ──
def _snapshot(tmp_path, color="#3182F6"):
    nodes = [DesignNode(id="1:1", name="수정", type="TEXT", path="", x=200, y=20, width=40, height=14, text="수정",
                        font_size=13, color=color),
             DesignNode(id="1:2", name="icon", type="TEXT", path="", x=20, y=100, width=20, height=20, text="🥩",
                        font_size=20, color="#000000")]
    fr = DesignFrame(file_key="KEY", node_id="1:0", name="목록", width=360, height=200, nodes=nodes)
    p = tmp_path / "design.json"
    p.write_text(DesignSnapshot(source="manual", created_at="t", frames=[fr]).model_dump_json(), encoding="utf-8")
    return p


def test_design_color_change_fails_and_emoji_is_not_checked(tmp_path):
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (192, 57, 43))])
    _, rep = analyze_image(ImageJob(image=err, design_snapshot=_snapshot(tmp_path), figma_node="1-0"),
                           tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)))
    assert ("DESIGN-COLOR", "FAIL") in _codes(rep)
    emoji = [r for r in rep.results if r.check_id == "DESIGN-TEXT" and "🥩" in r.message]
    assert emoji and emoji[0].status == "NOT_APPLICABLE"
    assert not any(r.check_id == "DESIGN-FONT" and r.status != "NOT_APPLICABLE" for r in rep.results)


def test_difference_already_in_baseline_is_known_not_fail(tmp_path):
    # 시안이 오래돼 원래부터 색이 다름(정상 이미지에도 같은 색) → 확인 필요, FAIL 아님
    blocks = [(200, 20, 40, 14, (240, 68, 82))]
    err, base = _screen(tmp_path / "err.png", blocks), _screen(tmp_path / "base.png", blocks)
    _, rep = analyze_image(ImageJob(image=err, baseline=base, design_snapshot=_snapshot(tmp_path), figma_node="1:0"),
                           tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)))
    col = [r for r in rep.results if r.check_id == "DESIGN-COLOR"]
    assert col and all(r.status == "REVIEW_REQUIRED" for r in col) and "정상 이미지에도 있던 차이" in col[0].message


def test_masked_region_text_is_not_used(tmp_path):
    spec = tmp_path / "spec.md"
    spec.write_text("## 2. 화면\n- \"홍길동\"\n", encoding="utf-8")
    img = _screen(tmp_path / "err.png", [(20, 20, 40, 14, INK)])
    _, rep = analyze_image(ImageJob(image=img, spec_files=[spec], spec_refs=["2. 화면"], masks_px=[(10, 10, 80, 40)]),
                           tmp_path / "runs", _ocr(("홍길동", 20, 20, 40, 14)))
    cap = json.loads((tmp_path / "runs" / rep.run_id / "capture.json").read_text(encoding="utf-8"))
    assert cap["elements"] == [] and cap["masked_regions"]


def test_cli_analyze_image_with_ocr_json(tmp_path, capsys):
    img = _screen(tmp_path / "err.png", [(20, 20, 40, 14, INK)])
    ocr = tmp_path / "ocr.json"
    ocr.write_text(json.dumps({"lines": [{"text": "다음", "words": [{"t": "다음", "x": 20, "y": 20, "w": 40, "h": 14}]}]}),
                   encoding="utf-8")
    code = main(["analyze-image", str(img), "--ocr-json", str(ocr), "--out", str(tmp_path / "runs"), "--os", "Android 13"])
    out = capsys.readouterr().out
    assert code == 0 and "분석 완료" in out and "OCR로 읽은 값" in out
    run = next((tmp_path / "runs").iterdir())
    assert (run / "report.html").exists() and (run / "checks.json").exists()
    assert json.loads((run / "image_meta.json").read_text(encoding="utf-8"))["meta"]["os"] == "Android 13"


def _text_snapshot(tmp_path):
    nodes = [DesignNode(id="2:1", name="label", type="TEXT", path="", x=20, y=20, width=80, height=14, text="총 주문 금액",
                        font_size=13, color="#333D4B"),
             DesignNode(id="2:2", name="menu", type="TEXT", path="", x=20, y=60, width=80, height=14, text="🥩 삼겹살",
                        font_size=13, color="#333D4B")]
    fr = DesignFrame(file_key="KEY", node_id="2:0", name="목록", width=360, height=200, nodes=nodes)
    p = tmp_path / "design_text.json"
    p.write_text(DesignSnapshot(source="manual", created_at="t", frames=[fr]).model_dump_json(), encoding="utf-8")
    return p


def test_design_text_change_confirmed_by_baseline_becomes_fail(tmp_path):
    # 2026-12-11 먹은만큼 '총 주문 금액'→'근액': 짝짓기는 비슷한 글자(low)라 확인 필요였음 →
    # 정상 이미지 같은 자리에서 시안 문구가 읽히고 픽셀도 바뀌었으면 FAIL
    snap = _text_snapshot(tmp_path)
    base = _screen(tmp_path / "base.png", [(20, 20, 80, 14, INK), (20, 60, 80, 14, INK)])
    err = _screen(tmp_path / "err.png", [(20, 20, 84, 14, INK), (20, 60, 80, 14, INK)])
    job = ImageJob(image=err, baseline=base, design_snapshot=snap, figma_node="2:0")
    _, rep = analyze_image(job, tmp_path / "runs", _ocr(("총 주문 근액", 20, 20, 84, 14), ("삼겹살", 20, 60, 80, 14)),
                           baseline_ocr=_ocr(("총 주문 금액", 20, 20, 80, 14), ("삼겹살", 20, 60, 80, 14)))
    txt = [r for r in rep.results if r.check_id == "DESIGN-TEXT"]
    assert any(r.status == "FAIL" and r.actual == "총 주문 근액" for r in txt)
    emoji = [r for r in txt if "삼겹살" in r.message]
    assert emoji and emoji[0].status == "NOT_APPLICABLE" and "글자 부분" in emoji[0].message
    # 정상 이미지가 없으면 같은 차이도 확인 필요까지만
    _, rep2 = analyze_image(ImageJob(image=err, design_snapshot=snap, figma_node="2:0"), tmp_path / "runs2",
                            _ocr(("총 주문 근액", 20, 20, 84, 14)))
    assert not any(r.status == "FAIL" for r in rep2.results if r.check_id == "DESIGN-TEXT")


# ── 2026-12-11 벤치마크(306건)에서 나온 오탐: 정상·검증 불가 이미지의 글자색 FAIL 7건 ──
def test_color_fail_needs_change_vs_baseline_beyond_tolerance(tmp_path):
    # 정상 이미지도 시안과 ΔE 9쯤 다르고(허용치 12 안), 오류 이미지는 거기서 ΔE 4만 더 달라 12를 살짝 넘음 → 확정 금지
    snap = _snapshot(tmp_path)  # 시안 #3182F6
    base = _screen(tmp_path / "base.png", [(200, 20, 40, 14, (36, 118, 224))])
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (22, 96, 200))])
    job = ImageJob(image=err, baseline=base, design_snapshot=snap, figma_node="1:0")
    _, rep = analyze_image(job, tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)), baseline_ocr=_ocr(("수정", 200, 20, 40, 14)))
    col = [r for r in rep.results if r.check_id == "DESIGN-COLOR"]
    assert col and not any(r.status == "FAIL" for r in col)
    assert any("정상 이미지와의 색 차이" in r.message for r in col if r.status == "REVIEW_REQUIRED")


def test_whole_screen_change_downgrades_design_fail(tmp_path):
    # 화면 전체가 어두운 덮개로 바뀜(팝업) → 글자색이 시안과 크게 달라도 확정하지 않음
    snap = _snapshot(tmp_path)
    base = _screen(tmp_path / "base.png", [(200, 20, 40, 14, (49, 130, 246))])
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (20, 55, 105))], bg=(110, 110, 110))
    job = ImageJob(image=err, baseline=base, design_snapshot=snap, figma_node="1:0")
    _, rep = analyze_image(job, tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)), baseline_ocr=_ocr(("수정", 200, 20, 40, 14)))
    assert not any(r.status == "FAIL" for r in rep.results)
    assert any("화면 대부분" in r.message for r in rep.results if r.check_id == "DESIGN-COLOR")


def test_real_color_change_with_baseline_still_fails(tmp_path):
    snap = _snapshot(tmp_path)
    base = _screen(tmp_path / "base.png", [(200, 20, 40, 14, (49, 130, 246))])
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (192, 57, 43))])
    job = ImageJob(image=err, baseline=base, design_snapshot=snap, figma_node="1:0")
    _, rep = analyze_image(job, tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)), baseline_ocr=_ocr(("수정", 200, 20, 40, 14)))
    assert any(r.status == "FAIL" and r.check_id == "DESIGN-COLOR" for r in rep.results)
