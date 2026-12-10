"""시각 회귀 (Phase 3-1) — 합성 이미지로 브라우저·네트워크 없이."""

import hashlib
import json

import numpy as np
import pytest
from PIL import Image

from autouiqa.checks.visual import ApproveError, approve, baseline_paths, check_visual, diff_regions
from autouiqa.models import BBox
from autouiqa.report.evidence import make_evidence
from tests.test_checks import _cap, _cfg, _el

W, H = 200, 300


def _img(fill=(255, 255, 255)):
    a = np.zeros((H, W, 3), dtype=np.uint8)
    a[:] = fill
    return a


def _save(path, arr):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr).save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _setup(tmp_path, base_arr, cur_arr, *, platform="test", elements=None, masked=None, base_masked=None):
    """기준 화면 폴더 + run 폴더(이번 스크린샷)를 만들고 (설정, capture) 반환."""
    run = tmp_path / "run"
    sha = _save(run / "home" / "x.png", cur_arr)
    cap = _cap(elements or [], width=W, masked=masked).model_copy(update={"screenshot_sha256": sha})
    cfg = _cfg(sources={"baseline_dir": str(tmp_path / "base")})
    png, meta = baseline_paths(tmp_path / "base", "home", "chromium", "d")
    _save(png, base_arr)
    meta.write_text(json.dumps({"platform": platform, "run_id": "r0", "approved_at": "t",
                                 "masked_regions": base_masked or []}), encoding="utf-8")
    return cfg, cap, run


# ── 영역 찾기 ──
def test_identical_images_have_no_regions():
    assert diff_regions(_img(), _img(), dpr=1, pixel_threshold=24, min_area_css=16) == []


def test_changed_box_found_in_css_px_with_dpr():
    cur = _img()
    cur[40:60, 20:80] = (0, 0, 0)  # 기기 픽셀 — dpr 2면 CSS (10,20) 30×10
    rs = diff_regions(_img(), cur, dpr=2, pixel_threshold=24, min_area_css=16)
    assert len(rs) == 1
    r = rs[0]
    assert (r.x, r.y, r.width, r.height, r.pixels) == (10, 20, 30, 10, 1200)


def test_render_noise_ignored():
    cur = _img()
    cur[5:, :] = (245, 245, 245)  # 채널 차이 10 — 임계값 24 이하
    cur[100, 100] = (0, 0, 0)  # 외딴 픽셀 1개 — 칸 안 2개 미만
    assert diff_regions(_img(), cur, dpr=1, pixel_threshold=24, min_area_css=16) == []


def test_letters_split_by_small_gap_stay_one_region():
    cur = _img()
    cur[10:20, 10:20] = 0
    cur[10:20, 28:38] = 0  # 8px 틈(한 칸) — 같은 글자줄
    assert len(diff_regions(_img(), cur, dpr=1, pixel_threshold=24, min_area_css=16)) == 1


def test_far_apart_changes_are_separate_regions():
    cur = _img()
    cur[10:20, 10:20] = 0
    cur[200:220, 150:190] = 0
    rs = diff_regions(_img(), cur, dpr=1, pixel_threshold=24, min_area_css=16)
    assert len(rs) == 2 and rs[0].pixels == 800  # 큰 것 먼저


def test_masked_area_change_ignored():
    cur = _img()
    cur[50:70, 50:70] = 0
    masks = [BBox(x=40, y=40, width=40, height=40)]
    assert diff_regions(_img(), cur, dpr=1, pixel_threshold=24, min_area_css=16, masks=masks) == []


# ── 검사 판정 ──
def test_no_baseline_dir_is_not_applicable():
    rs = check_visual(_cap([], width=W), _cfg(), "c", None)
    assert [r.status for r in rs] == ["NOT_APPLICABLE"]


def test_missing_baseline_file_is_not_applicable(tmp_path):
    cfg = _cfg(sources={"baseline_dir": str(tmp_path / "base")})
    rs = check_visual(_cap([], width=W), cfg, "c", tmp_path)
    assert rs[0].status == "NOT_APPLICABLE" and "approve" in rs[0].message


def test_other_os_baseline_is_not_applicable(tmp_path):
    cfg, cap, run = _setup(tmp_path, _img(), _img(), platform="Darwin 24")
    rs = check_visual(cap, cfg, "c", run)
    assert rs[0].status == "NOT_APPLICABLE" and "OS" in rs[0].message


def test_width_change_is_not_applicable(tmp_path):
    cfg, cap, run = _setup(tmp_path, np.zeros((H, W + 10, 3), dtype=np.uint8), _img())
    assert check_visual(cap, cfg, "c", run)[0].status == "NOT_APPLICABLE"


def test_same_image_passes(tmp_path):
    cfg, cap, run = _setup(tmp_path, _img(), _img())
    assert [r.status for r in check_visual(cap, cfg, "c", run)] == ["PASS"]


def test_change_is_review_named_after_element_never_fail(tmp_path):
    cur = _img()
    cur[100:120, 30:90] = 0
    els = [_el(0, "페이지 전체", x=0, y=0, w=W, h=H), _el(1, "참여자 이름", x=20, y=95, w=120, h=30)]
    cfg, cap, run = _setup(tmp_path, _img(), cur, elements=els)
    rs = check_visual(cap, cfg, "c", run)
    assert [r.status for r in rs] == ["REVIEW_REQUIRED"]
    r = rs[0]
    assert "참여자 이름" in r.message and r.bbox.x == 30 and r.bbox.width == 60
    assert r.selector == "div:nth-of-type(2)"  # 가장 작은 포함 요소


def test_height_change_reported_and_overlap_compared(tmp_path):
    taller = np.vstack([_img(), _img()[:50]])
    cfg, cap, run = _setup(tmp_path, _img(), taller)
    rs = check_visual(cap, cfg, "c", run)
    assert sorted(r.status for r in rs) == ["PASS", "REVIEW_REQUIRED"]
    assert any("높이" in r.message for r in rs)


def test_baseline_mask_also_excluded(tmp_path):
    cur = _img()
    cur[10:30, 10:30] = 0
    cfg, cap, run = _setup(tmp_path, _img(), cur, base_masked=[{"x": 0, "y": 0, "width": 40, "height": 40}])
    assert [r.status for r in check_visual(cap, cfg, "c", run)] == ["PASS"]


def test_evidence_shows_baseline_and_current_side_by_side(tmp_path):
    cur = _img()
    cur[100:120, 30:90] = 0
    cfg, cap, run = _setup(tmp_path, _img(), cur)
    r = check_visual(cap, cfg, "c", run)[0]
    before = (run / "home" / "x.png").read_bytes()
    img = make_evidence(run, cap, r, "evidence/v.png")
    assert img.path == "evidence/v.png"
    with Image.open(run / img.path) as im:
        single = min(W, 30 + 60 + 120) - max(0, 30 - 120)
        assert im.width == single * 2 + 12
    assert (run / "home" / "x.png").read_bytes() == before  # 원본 불변


# ── 승인 ──
def _run_dir(tmp_path, arr, sha_override=None):
    run = tmp_path / "run1"
    sha = _save(run / "home" / "chromium_d.png", arr)
    cap = _cap([], width=W).model_copy(update={"screenshot": "home/chromium_d.png",
                                               "screenshot_sha256": sha_override or sha})
    (run / "home" / "chromium_d.json").write_text(cap.model_dump_json(), encoding="utf-8")
    (run / "run.json").write_text(json.dumps({
        "run_id": "run1", "project": "t", "config_sha256": "", "tool_version": "0", "started_at": "t",
        "duration_sec": 0, "captures": ["home/chromium_d.json"], "counts": {"OK": 1}}), encoding="utf-8")
    return run


def test_approve_copies_screenshot_with_meta(tmp_path):
    cfg = _cfg(sources={"baseline_dir": str(tmp_path / "base")})
    run = _run_dir(tmp_path, _img())
    written = approve(cfg, run)
    png, meta = baseline_paths(tmp_path / "base", "home", "chromium", "d")
    assert written == [png] and png.read_bytes() == (run / "home" / "chromium_d.png").read_bytes()
    m = json.loads(meta.read_text(encoding="utf-8"))
    assert m["run_id"] == "run1" and m["platform"] == "test"


def test_approve_refuses_overwrite_then_keeps_history(tmp_path):
    cfg = _cfg(sources={"baseline_dir": str(tmp_path / "base")})
    run = _run_dir(tmp_path, _img())
    approve(cfg, run)
    with pytest.raises(ApproveError, match="이미"):
        approve(cfg, run)
    approve(cfg, run, overwrite=True)
    assert len(list((tmp_path / "base" / "_history").rglob("chromium_d.png"))) == 1


def test_approve_refuses_modified_screenshot(tmp_path):
    cfg = _cfg(sources={"baseline_dir": str(tmp_path / "base")})
    run = _run_dir(tmp_path, _img(), sha_override="0" * 64)
    with pytest.raises(ApproveError, match="해시"):
        approve(cfg, run)
    assert not (tmp_path / "base").exists()


def test_approve_needs_baseline_dir(tmp_path):
    with pytest.raises(ApproveError, match="baseline_dir"):
        approve(_cfg(), _run_dir(tmp_path, _img()))
