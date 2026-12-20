"""이미지 품질 감지(JPEG 압축·저해상도) — 2026-12-20. 합성 이미지만, 네트워크·OCR 없이.

벤치마크(2026-12-11) 남은 FAIL 오탐 2건(JPEG 품질 20, 40%로 줄였다 키운 저해상도)에서 출발.
품질이 낮은 이미지에서는 픽셀 색·OCR 추정이 틀어지므로 결함을 확정하지 않는다.
"""

import io

from PIL import Image, ImageDraw

from autouiqa.collect.image_quality import assess_image_quality, jpeg_quality
from autouiqa.image_analysis import ImageJob, analyze_image
from autouiqa.ocr import OcrLine, OcrWord
from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, DesignSnapshot

BG, INK = (255, 255, 255), (51, 61, 75)


def _busy(size=(360, 400)) -> Image.Image:
    """글자처럼 가는 줄이 많은 화면(선명도 측정에 필요한 경계가 충분함)."""
    im = Image.new("RGB", size, BG)
    d = ImageDraw.Draw(im)
    for row in range(60, size[1] - 10, 18):
        for col in range(12, size[0] - 12, 9):
            if (row * 7 + col * 3) % 5:
                d.rectangle([col, row, col + 1 + (col % 3), row + 9], fill=INK)
    return im


def _save(im: Image.Image, path, **kw):
    im.save(path, **kw)
    return path


def _lowres(im: Image.Image, s=0.4) -> Image.Image:
    small = im.resize((int(im.width * s), int(im.height * s)), Image.BILINEAR)
    return small.resize(im.size, Image.BILINEAR)


def test_sharp_png_is_ok(tmp_path):
    q = assess_image_quality(_save(_busy(), tmp_path / "a.png"))
    assert q.format == "PNG" and q.jpeg_quality is None
    assert q.sharpness is not None and q.sharpness > 0.8
    assert not q.low and q.reasons == []


def test_upscaled_low_resolution_is_low(tmp_path):
    for s in (0.4, 0.6):
        q = assess_image_quality(_save(_lowres(_busy(), s), tmp_path / f"low{s}.png"))
        assert q.low, (s, q)
        assert any("흐림" in r for r in q.reasons)


def test_jpeg_quality_estimate_from_tables(tmp_path):
    for target in (20, 50, 75, 90):
        p = _save(_busy(), tmp_path / f"q{target}.jpg", quality=target)
        est = jpeg_quality(p)
        assert est is not None and abs(est - target) <= 3, (target, est)
    assert jpeg_quality(_save(_busy(), tmp_path / "x.png")) is None


def test_heavy_jpeg_is_low_but_normal_jpeg_is_ok(tmp_path):
    q20 = assess_image_quality(_save(_busy(), tmp_path / "q20.jpg", quality=20))
    assert q20.low and any("JPEG" in r for r in q20.reasons)
    q90 = assess_image_quality(_save(_busy(), tmp_path / "q90.jpg", quality=90))
    assert not q90.low, q90


def test_too_few_edges_means_unknown_not_low(tmp_path):
    im = Image.new("RGB", (360, 200), BG)
    ImageDraw.Draw(im).rectangle([20, 20, 59, 33], fill=INK)
    q = assess_image_quality(_save(_lowres(im), tmp_path / "plain.png"))
    assert q.sharpness is None and not q.low  # 판단할 경계가 없으면 '낮음'으로 몰지 않음


# ── 분석에 반영: 품질 낮은 이미지는 FAIL 확정 안 함 ──
def _snapshot(tmp_path):
    nodes = [DesignNode(id="1:1", name="수정", type="TEXT", path="", x=200, y=20, width=40, height=14, text="수정",
                        font_size=13, color="#3182F6")]
    fr = DesignFrame(file_key="KEY", node_id="1:0", name="목록", width=360, height=400, nodes=nodes)
    p = tmp_path / "design.json"
    p.write_text(DesignSnapshot(source="manual", created_at="t", frames=[fr]).model_dump_json(), encoding="utf-8")
    return p


def _err_screen():
    im = _busy()
    ImageDraw.Draw(im).rectangle([200, 20, 239, 33], fill=(192, 57, 43))  # 시안 파랑 → 빨강(진짜 색 결함)
    return im


def _ocr(_p):
    return [OcrLine("수정", [OcrWord("수정", 200, 20, 40, 14)])]


def _run(tmp_path, img):
    job = ImageJob(image=img, design_snapshot=_snapshot(tmp_path), figma_node="1:0")
    return analyze_image(job, tmp_path / "runs", _ocr)


def test_sharp_png_color_defect_still_fails(tmp_path):
    run_dir, rep = _run(tmp_path, _save(_err_screen(), tmp_path / "err.png"))
    assert any(r.check_id == "DESIGN-COLOR" and r.status == "FAIL" for r in rep.results)
    assert not any(r.check_id == "IMAGE-QUALITY" and r.status != "PASS" for r in rep.results)


def test_low_quality_images_downgrade_fail_to_review(tmp_path):
    for name, img in [("err_q20.jpg", lambda p: _save(_err_screen(), p, quality=20)),
                      ("err_low.png", lambda p: _save(_lowres(_err_screen()), p))]:
        run_dir, rep = analyze_image(ImageJob(image=img(tmp_path / name), design_snapshot=_snapshot(tmp_path),
                                              figma_node="1:0"), tmp_path / f"runs_{name}", _ocr)
        assert not any(r.status == "FAIL" for r in rep.results), name
        iq = [r for r in rep.results if r.check_id == "IMAGE-QUALITY"]
        assert iq and iq[0].status == "REVIEW_REQUIRED", name
        assert any("이미지 품질" in r.message for r in rep.results if r.check_id.startswith("DESIGN-")), name
