"""오류 위치 표시 이미지·좌표 (Defect Image Analysis Phase 4) — 합성 이미지 + 가짜 OCR."""

import json

import numpy as np
from PIL import Image

from autouiqa.image_analysis import ImageJob, analyze_image
from autouiqa.models import BBox
from autouiqa.report.annotate import Mark, draw_annotated, to_pixels
from autouiqa.report.image_report import finalize_image_report
from test_image_analysis import INK, _ocr, _screen, _snapshot


def test_pixel_and_normalized_coords():
    px, norm = to_pixels(BBox(x=100, y=50, width=20, height=10), 3.0, (1080, 2280))
    assert px == [300, 150, 60, 30] and norm == [round(300 / 1080, 5), round(150 / 2280, 5), round(60 / 1080, 5), round(30 / 2280, 5)]
    assert to_pixels(BBox(x=400, y=10, width=10, height=10), 1.0, (360, 760)) == ([], [])  # 이미지 밖
    assert to_pixels(BBox(x=350, y=10, width=30, height=10), 1.0, (360, 760))[0] == [350, 10, 10, 10]  # 잘라냄


def test_marks_do_not_cover_defect_area_and_notes_go_below():
    src = Image.new("RGB", (360, 200), (255, 255, 255))
    src.paste((51, 61, 75), (100, 80, 160, 94))
    box = BBox(x=100, y=80, width=60, height=14)
    out = draw_annotated(src, [Mark(1, "FAIL", "글자색 다름", [box]), Mark(2, "REVIEW_REQUIRED", "위치 없는 항목", [])], 1.0)
    assert out.height > src.height  # 설명은 이미지 아래 별도 영역
    a = np.asarray(out)[80:94, 100:160]
    assert (a == (51, 61, 75)).all(axis=2).mean() > 0.95  # 결함 자리 안은 칠하지 않음(상자는 바깥 테두리)
    assert tuple(np.asarray(out)[78, 120]) == (220, 38, 38)  # 빨간 테두리(확정 결함)


def test_finalize_writes_images_coords_and_keeps_original(tmp_path):
    base = _screen(tmp_path / "base.png", [(200, 20, 40, 14, (49, 130, 246)), (200, 60, 40, 14, (49, 130, 246))])
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (192, 57, 43)), (200, 60, 40, 14, (192, 57, 43))])
    before = err.read_bytes()
    from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, DesignSnapshot
    nodes = [DesignNode(id=f"1:{i}", name="수정", type="TEXT", path="", x=200, y=y, width=40, height=14, text="수정",
                        font_size=13, color="#3182F6") for i, y in ((1, 20), (2, 60))]
    snap = tmp_path / "d.json"
    snap.write_text(DesignSnapshot(source="manual", created_at="t", frames=[
        DesignFrame(file_key="K", node_id="1:0", name="목록", width=360, height=200, nodes=nodes)]).model_dump_json(), encoding="utf-8")
    run_dir, _ = analyze_image(ImageJob(image=err, baseline=base, design_snapshot=snap, figma_node="1:0"), tmp_path / "runs",
                               _ocr(("수정", 200, 20, 40, 14), ("수정", 200, 60, 40, 14)),
                               baseline_ocr=_ocr(("수정", 200, 20, 40, 14), ("수정", 200, 60, 40, 14)))
    done = finalize_image_report(run_dir)
    for f in ("annotated.png", "comparison.png", "diff.png", "defects.json", "report.html", "original.png"):
        assert (run_dir / f).exists(), f
    assert err.read_bytes() == before and (run_dir / "input" / "original.png").read_bytes() == before
    data = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))
    # 같은 원인(같은 글자·같은 색 변화) 2곳 → 결함 1건, 위치 2곳. 같은 자리 시각 비교는 따로 세지 않고 근거로 붙음
    assert len(data["defects"]) == 1 and data["defects"][0]["status"] == "FAIL"
    places = data["defects"][0]["location"]["places"]
    assert [p["bbox_px"] for p in places] == [[200, 20, 40, 14], [200, 60, 40, 14]]
    assert places[0]["bbox_norm"] == [round(200 / 360, 5), round(20 / 200, 5), round(40 / 360, 5), round(14 / 200, 5)]
    assert any(e["type"] == "BASELINE" for e in data["defects"][0]["evidence"])
    assert done["images"]["diff"] == "diff.png"


def test_no_baseline_means_no_diff_image(tmp_path):
    err = _screen(tmp_path / "err.png", [(200, 20, 40, 14, (192, 57, 43))])
    run_dir, _ = analyze_image(ImageJob(image=err, design_snapshot=_snapshot(tmp_path), figma_node="1:0"),
                               tmp_path / "runs", _ocr(("수정", 200, 20, 40, 14)))
    done = finalize_image_report(run_dir)
    assert done["images"]["diff"] is None and not (run_dir / "diff.png").exists()
    assert (run_dir / "comparison.png").exists()


def test_blocked_input_has_no_images(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    run_dir, _ = analyze_image(ImageJob(image=bad), tmp_path / "runs", _ocr())
    done = finalize_image_report(run_dir)
    assert not (run_dir / "annotated.png").exists() and "표시 이미지 없음" in done["images"]["note"]


def test_small_visual_diff_inside_text_box_is_merged():
    # 2026-12-11 실측: 글자 한 자('금'→'근')만 바뀌면 변화 영역(14×8)이 글자 상자(74×14)보다 훨씬 작아 IoU<0.3 → 따로 남았음
    from autouiqa.image_analysis import merge_same_spot
    from autouiqa.models import CheckResult
    def res(cid, st, b):
        return CheckResult(check_id=cid, status=st, severity="medium", confidence="medium", screen_id="s", browser="image",
                           viewport="image", capture="capture.json", rule="r", message=cid, fingerprint=cid, bbox=b)
    out = merge_same_spot([res("DESIGN-TEXT", "FAIL", BBox(x=29, y=551, width=74, height=14)),
                           res("VISUAL-DIFF", "REVIEW_REQUIRED", BBox(x=76, y=557, width=14, height=8)),
                           res("VISUAL-DIFF", "REVIEW_REQUIRED", BBox(x=200, y=300, width=10, height=10))])
    assert [r.check_id for r in out] == ["DESIGN-TEXT", "VISUAL-DIFF"]
    assert any(e.type == "BASELINE" for e in out[0].evidence)
