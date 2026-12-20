"""Defect Image Analysis — 사람이 캡처한 오류 스크린샷 분석 (2026-12-11).

입력: 오류 이미지(필수) + 정상 이미지·기획서·Figma 스냅샷·환경 정보(선택).
결과 폴더는 기존 run 폴더와 같은 형식(run.json·capture·checks.json)이라 report·export·ai-review를 그대로 쓴다.

판정 원칙(설계: docs/architecture/defect-image-analysis.md)
- 기준 자료가 없으면 결함을 확정하지 않는다.
- OCR로 읽은 글자 불일치는 기본 확인 필요다. 정상 이미지에서 같은 자리 픽셀이 실제로 바뀌었고
  같은 엔진이 기준 글자를 읽었을 때만 FAIL을 유지한다(오독 오탐 방지).
- 이미지로 확인할 수 없는 검사는 NOT_APPLICABLE로 남긴다. PASS로 처리하지 않는다.
- 배율 차이는 결함이 아니다. 정상 이미지는 같은 가로세로 비율이면 크기만 맞춰 비교하고, 비율이 다르면 비교하지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from autouiqa import __version__
from autouiqa.checks.design import check_design
from autouiqa.checks.rules import check_broken_text, make
from autouiqa.checks.spec_text import extract_quotes, norm
from autouiqa.checks.spec_text import check_spec_text
from autouiqa.checks.visual import diff_regions
from autouiqa.collect.image_quality import ImageQuality, assess_image_quality
from autouiqa.collect.image import ImageInputError, ImageMeta, build_capture, paint_masks, validate_image
from autouiqa.config import ProjectConfig
from autouiqa.models import BBox, Capture, CheckReport, CheckResult, Evidence, RunManifest
from autouiqa.ocr import OcrLine

OcrFn = Callable[[Path], list[OcrLine]]
VISUAL_RULE = "정상 이미지와 같은 크기로 맞춘 뒤 채널 차이가 임계값을 넘는 픽셀이 모인 영역 — 의도된 변경일 수 있어 확인 필요"
OCR_NOTE = "OCR로 읽은 글자라 오독일 수 있음"
ASPECT_TOL = 0.01
SCALED_BLUR, SCALED_THRESHOLD = 2, 40

# 이미지로 확인할 수 없는 검사 — 결과표에 "검사 안 함(이유)"로 남긴다
NOT_FROM_IMAGE = {
    "TEXT-TRUNCATION": "글자 잘림은 요소 크기·overflow 값이 필요(이미지엔 없음)",
    "LAYOUT-HSCROLL": "가로 스크롤은 문서 폭 값이 필요",
    "LAYOUT-OFFSCREEN": "화면 밖 요소는 DOM 위치가 필요",
    "IMAGE-LOAD": "이미지 로드 실패는 원본 크기·요청 결과가 필요",
    "IMAGE-RATIO": "이미지 비율 왜곡은 원본 이미지 비율이 필요",
    "IMAGE-ALT": "대체 텍스트는 DOM 속성",
    "RUNTIME-ERROR": "콘솔·네트워크 오류는 이미지에 없음",
    "A11Y-AXE": "접근성 속성은 DOM이 필요",
    "A11Y-TOUCH-TARGET": "실제 터치 영역은 요소 크기가 필요(글자 위치만으로 판단 안 함)",
    "LAYOUT-TEXT-OVERLAP": "글자 겹침은 줄 영역 값이 필요(OCR 상자로는 아직 판단 안 함)",
    "DESIGN-FONT": "글자 크기·굵기·글꼴은 이미지에서 정확히 잴 수 없음",
    "TEXT-DOUBLE-SPACE": "OCR은 띄어쓰기를 안정적으로 읽지 못함",
}


@dataclass
class ImageJob:
    image: Path
    screen_id: str = "image"
    screen_name: str = "오류 이미지"
    baseline: Path | None = None
    spec_files: list[Path] = field(default_factory=list)
    spec_refs: list[str] = field(default_factory=list)
    design_snapshot: Path | None = None
    figma_node: str | None = None  # "8:162" 또는 URL의 node-id(8-162)
    css_width: float | None = None
    masks_px: list[tuple[int, int, int, int]] = field(default_factory=list)  # 오류 이미지 픽셀 좌표
    meta: ImageMeta = field(default_factory=ImageMeta)
    image_color_delta_e: float = 12.0  # 픽셀 추정 글자색 오차(2026-12-11 보정 p95 9.5)보다 크게 — 벤치마크로 다시 확인


def figma_node_from(value: str | None) -> str | None:
    """Figma URL(…?node-id=8-162) 또는 '8:162'/'8-162' → '8:162'."""
    if not value:
        return None
    if "node-id=" in value:
        value = value.split("node-id=", 1)[1].split("&", 1)[0]
    return value.replace("-", ":").strip()


def _config(job: ImageJob, baseline_dir: Path | None) -> ProjectConfig:
    screen = {"id": job.screen_id, "name": job.screen_name, "url": "/", "spec_refs": job.spec_refs}
    frame_key = None
    if job.design_snapshot and job.figma_node and job.design_snapshot.exists():
        from autouiqa.sources.design_snapshot import load_snapshot
        fr = load_snapshot(job.design_snapshot).frame(job.figma_node)
        frame_key = fr.file_key if fr else "unknown"
        screen["figma"] = {"file_key": frame_key, "node_id": job.figma_node}
    return ProjectConfig.model_validate({
        "name": "image-analysis", "base_url": "http://image.invalid", "screens": [screen],
        "tolerances": {"color_delta_e": job.image_color_delta_e},
        "sources": {"spec_files": [str(p) for p in job.spec_files],
                    "design_snapshot": str(job.design_snapshot) if job.design_snapshot else None,
                    "baseline_dir": str(baseline_dir) if baseline_dir else None},
    })


def _references(job: ImageJob) -> tuple[list[str], float | None]:
    """기준 문구(기획서 인용·시안 글자)와 시안 프레임 폭."""
    refs, width = [], None
    if job.spec_files and job.spec_refs:
        quotes, _ = extract_quotes(job.spec_files, job.spec_refs)
        refs += [q.text for q in quotes]
    if job.design_snapshot and job.figma_node and job.design_snapshot.exists():
        from autouiqa.sources.design_snapshot import load_snapshot
        fr = load_snapshot(job.design_snapshot).frame(job.figma_node)
        if fr:
            width = fr.width
            refs += [n.text for n in fr.nodes if n.type == "TEXT" and n.text]
    return refs, width


def _not_applicable(cap: Capture, rel: str) -> list[CheckResult]:
    return [make(cid, why, cap, rel, "NOT_APPLICABLE", f"이미지로 확인 불가 — {why}", target="image-scope")
            for cid, why in NOT_FROM_IMAGE.items()]


def _overlaps(a: BBox, b: BBox) -> bool:
    return a.x < b.x + b.width and b.x < a.x + a.width and a.y < b.y + b.height and b.y < a.y + a.height


def _grow(r: BBox, px: float = 4) -> BBox:
    return BBox(x=r.x - px, y=r.y - px, width=r.width + 2 * px, height=r.height + 2 * px)


def _texts_in(cap: Capture | None, r: BBox) -> list[str]:
    """바뀐 영역 주변(4px)의 글자 — 글자가 길어진 경우처럼 바뀐 픽셀이 원래 글자 상자 바로 옆일 수 있음."""
    if cap is None:
        return []
    g = _grow(r)
    return [e.text for e in cap.elements if _overlaps(e.bbox, g)]


def _visual(cap: Capture, base_cap: Capture | None, run_dir: Path, rel: str, job: ImageJob,
            cfg: ProjectConfig) -> tuple[list[CheckResult], list[BBox]]:
    if not job.baseline:
        return [make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "NOT_APPLICABLE", "정상(기준) 이미지가 입력되지 않음")], []
    try:
        validate_image(job.baseline)
    except ImageInputError as e:
        return [make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "BLOCKED", f"정상 이미지 사용 불가 — {e}")], []
    with Image.open(run_dir / "original.png") as im:
        cur = np.asarray(im.convert("RGB"))
    with Image.open(job.baseline) as im:
        base_im = im.convert("RGB")
    H, W = cur.shape[:2]
    k = base_im.width / W  # 오류 이미지 마스크를 정상 이미지 크기로 옮겨 같은 자리를 가림
    paint_masks(base_im, [(round(x * k), round(y * k), round(w * k), round(h * k)) for x, y, w, h in job.masks_px])
    ar_c, ar_b = H / W, base_im.height / base_im.width
    if abs(ar_c - ar_b) / ar_b > ASPECT_TOL:
        return [make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "BLOCKED",
                     f"정상 이미지와 가로세로 비율이 다름({base_im.width}×{base_im.height} ↔ {W}×{H}) — 다른 기기·화면 크기라 픽셀 비교 안 함",
                     target="aspect")], []
    note = ""
    dpr = cap.viewport.device_scale_factor
    tol = cfg.tolerances
    thr, scaled = tol.visual_pixel_threshold, base_im.size != (W, H)
    if scaled:  # 배율만 다름 → 작은 쪽 크기로 줄여 비교(결함 아님). 줄인 이미지는 별도 파일
        note = f" (정상 이미지 {base_im.width}×{base_im.height}, 오류 이미지 {W}×{H} — 작은 쪽 크기로 맞춰 비교)"
        if base_im.width < W:
            cur = np.asarray(Image.fromarray(cur).resize(base_im.size, Image.BOX))
            dpr = dpr * base_im.width / W
        else:
            base_im = base_im.resize((W, H), Image.BOX)
    base_im.save(run_dir / "baseline.png")
    base = np.asarray(base_im)
    a, b = base, cur
    if scaled:
        # 다른 배율로 렌더링한 화면은 글자 모양 자체가 달라 픽셀이 어긋남(2026-12-11 먹은만큼 6화면 1배↔3배: 영역 91곳)
        # → 둘 다 흐리게(반경 2) + 임계값 40으로 비교(같은 측정 25곳). 남는 차이는 신뢰 낮음으로 표시
        from PIL import ImageFilter
        a = np.asarray(Image.fromarray(base).filter(ImageFilter.BoxBlur(SCALED_BLUR)))
        b = np.asarray(Image.fromarray(cur).filter(ImageFilter.BoxBlur(SCALED_BLUR)))
        thr = max(thr, SCALED_THRESHOLD)
    regions = diff_regions(a, b, dpr=dpr, pixel_threshold=thr, min_area_css=tol.visual_min_area_px,
                           masks=list(cap.masked_regions))
    ev = [Evidence(type="BASELINE", ref=str(run_dir / "baseline.png"), quote=f"정상 이미지 {job.baseline.name}{note}")]
    if not regions:
        return [make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "PASS", f"정상 이미지와 같음(잡음 허용 범위 안){note}",
                     evidence=ev, target="page")], []
    out, boxes = [], []
    for r in regions[:10]:
        box = BBox(x=r.x, y=r.y, width=r.width, height=r.height)
        boxes.append(box)
        before, after = _texts_in(base_cap, box), _texts_in(cap, box)
        if before != after and (before or after):
            what = f"글자 '{' / '.join(before) or '(없음)'}' → '{' / '.join(after) or '(없음)'}' ({OCR_NOTE})"
        else:
            what = _color_change(base, cur, r, dpr) or "글자 변화는 읽히지 않음(색·모양·이미지 변화일 수 있음)"
        caveat = " — 배율이 달라 렌더링 차이일 수 있음(같은 기기·배율 정상 이미지 권장)" if scaled else ""
        res = make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "REVIEW_REQUIRED",
                   f"정상 이미지와 다른 영역 (x {r.x:.0f}, y {r.y:.0f}, {r.width:.0f}×{r.height:.0f}px) — {what}{note}{caveat}",
                   expected=" / ".join(before) or None, actual=" / ".join(after) or None, evidence=ev,
                   confidence="low" if scaled else "high",
                   target=f"region:{round(r.x / 40)}:{round(r.y / 40)}", group_by_expected=False)
        out.append(res.model_copy(update={"bbox": box}))
    if len(regions) > 10:
        out.append(make("VISUAL-DIFF", VISUAL_RULE, cap, rel, "REVIEW_REQUIRED",
                        f"바뀐 영역이 {len(regions)}곳 — 큰 것 10곳만 표시", evidence=ev, target="many-regions"))
    return out, boxes


def _color_change(base: np.ndarray, cur: np.ndarray, r, dpr: float) -> str | None:
    from autouiqa.collect.image import estimate_colors
    box = (int(r.x * dpr) - 1, int(r.y * dpr) - 1, int((r.x + r.width) * dpr) + 2, int((r.y + r.height) * dpr) + 2)
    a, b = estimate_colors(base, box), estimate_colors(cur, box)
    if not a or not b:
        return None
    hx = lambda c: "#%02X%02X%02X" % c
    if a[0] != b[0] and a[1] == b[1]:
        return f"같은 자리 글자·모양 색이 {hx(a[0])} → {hx(b[0])}로 보임"
    if a[1] != b[1]:
        return f"배경색이 {hx(a[1])} → {hx(b[1])}로 보임"
    return None


def _ocr_guard(results: list[CheckResult], changed: list[BBox], base_cap: Capture | None) -> list[CheckResult]:
    """OCR 글자 불일치(SPEC-TEXT·DESIGN-TEXT)는 정상 이미지로 확인될 때만 FAIL.
    확인 조건: 그 자리 픽셀이 정상 이미지와 실제로 다르고, 정상 이미지 OCR이 같은 자리에서 기대 문구를 읽음.
    - 확인되면: FAIL 유지, 글자 짝짓기 신뢰가 낮아(low) 확인 필요였던 것도 FAIL로 올림(근거: 기준 문구·정상 이미지·바뀐 픽셀)
    - 확인 안 되면: FAIL도 확인 필요로 낮춤"""
    out = []
    for r in results:
        mismatch = r.check_id in ("SPEC-TEXT", "DESIGN-TEXT") and r.bbox is not None and r.expected and r.actual \
            and r.status in ("FAIL", "REVIEW_REQUIRED") and norm(r.expected) != norm(r.actual)
        if not mismatch:
            out.append(r)
            continue
        pixel_changed = any(_overlaps(_grow(r.bbox), b) for b in changed)
        base_reads = any(norm(t) == norm(r.expected) for t in _texts_in(base_cap, r.bbox))
        if pixel_changed and base_reads:
            out.append(r.model_copy(update={"status": "FAIL", "confidence": "medium",
                                            "message": f"{r.message} — 정상 이미지의 같은 자리는 '{r.expected}'(픽셀도 바뀜)"}))
        elif r.status == "FAIL":
            why = "정상 이미지 없음" if base_cap is None else ("그 자리 픽셀은 정상 이미지와 같음" if not pixel_changed
                                                           else "정상 이미지에서도 기대 문구로 읽히지 않음")
            out.append(r.model_copy(update={"status": "REVIEW_REQUIRED", "confidence": "low",
                                            "message": f"{r.message} — {OCR_NOTE}, 확정 못 함({why})"}))
        else:
            out.append(r.model_copy(update={"message": f"{r.message} — {OCR_NOTE}"}))
    return out


_READABLE = re.compile(r"[0-9A-Za-z\uac00-\ud7a3\u3131-\u318e]")
_UNREADABLE = re.compile(r"[^\w\s.,·:;!?%()\[\]/~+\-'\"₩원]")  # 이모지 등 OCR이 못 읽는 기호


def _design_node_box(job: ImageJob, target: str | None) -> tuple[BBox | None, str | None]:
    if not (target and target.startswith("design:") and job.design_snapshot and job.figma_node):
        return None, None
    from autouiqa.sources.design_snapshot import load_snapshot
    fr = load_snapshot(job.design_snapshot).frame(job.figma_node)
    nid = target.split(":", 1)[1].rsplit(":", 1)[0] if target.count(":") > 2 else target.split(":", 1)[1]
    n = next((x for x in (fr.nodes if fr else []) if x.id == nid), None)
    return (BBox(x=n.x, y=n.y, width=n.width, height=n.height), n.text) if n else (None, None)


def _missing_guard(results: list[CheckResult], job: ImageJob, changed: list[BBox], has_base: bool,
                   cap: Capture, rel: str) -> list[CheckResult]:
    """시안 글자가 '화면에 없음'으로 나온 것 중 OCR이 못 읽은 경우를 가른다.
    - 글자·숫자가 없는 기호·이모지: OCR이 읽지 못함 → 이미지로 확인 불가(NOT_APPLICABLE)
    - 정상 이미지가 있고 그 자리 픽셀이 같음: 정상일 때와 그대로인 자리 → OCR이 못 읽은 것(NOT_APPLICABLE)
    - 그 밖: 확인 필요 유지 + 'OCR이 못 읽었을 수 있음'"""
    out = []
    for r in results:
        if r.check_id == "SPEC-TEXT" and r.status == "REVIEW_REQUIRED" and "이 화면에 없음" in r.message:
            out.append(r.model_copy(update={"message": f"{r.message} ({OCR_NOTE} — OCR이 못 읽었을 수 있음)"}))
            continue
        if not (r.check_id == "DESIGN-TEXT" and r.status == "REVIEW_REQUIRED" and "화면에 없음" in r.message):
            out.append(r)
            continue
        box, text = _design_node_box(job, r.selector)
        text = text or r.expected or ""
        readable = norm(_UNREADABLE.sub("", text))
        page = {norm(e.text) for e in cap.elements}
        if not _READABLE.search(text):
            out.append(r.model_copy(update={"status": "NOT_APPLICABLE",
                                            "message": f"시안 '{text}'는 글자·숫자가 없는 기호·이모지 — OCR로 확인 불가"}))
        elif readable != norm(text) and readable in page:
            out.append(r.model_copy(update={"status": "NOT_APPLICABLE",
                                            "message": f"시안 '{text}'의 글자 부분 '{readable}'는 화면에 있음 — 기호·이모지 부분은 OCR로 확인 불가"}))
        elif has_base and box is not None and not any(_overlaps(box, b) for b in changed):
            out.append(r.model_copy(update={"status": "NOT_APPLICABLE",
                                            "message": f"시안 '{text}' 자리가 정상 이미지와 픽셀이 같음 — OCR이 못 읽은 것으로 보고 판정 안 함"}))
        else:
            out.append(r.model_copy(update={"message": f"{r.message} ({OCR_NOTE} — OCR이 못 읽었을 수 있음)"}))
    return out


def _known_color_tolerance(results: list[CheckResult], base_cap: Capture | None, cfg: ProjectConfig,
                           rel: str) -> list[CheckResult]:
    """'알려진 차이'는 기준 때와 값이 정확히 같아야 인정되는데, 이미지에서 추정한 색은 매번 조금씩 다르다.
    정상 이미지에서도 같은 시안 차이가 있고 두 추정 색의 차이가 허용치 이내면 알려진 차이(확인 필요)로 본다."""
    if base_cap is None:
        return results
    from autouiqa.checks.design import _check_design, delta_e, parse_css_color
    before = {r.fingerprint: r for r in _check_design(base_cap, cfg, rel) if r.check_id == "DESIGN-COLOR" and r.status == "FAIL"}
    out = []
    for r in results:
        b = before.get(r.fingerprint)
        if r.check_id == "DESIGN-COLOR" and r.status == "FAIL" and b is not None:
            ca, cb = parse_css_color(r.actual), parse_css_color(b.actual)
            if ca and cb and delta_e(ca, cb) <= cfg.tolerances.color_delta_e:
                msg = r.message.split(" — 기준 화면 때")[0]
                r = r.model_copy(update={"status": "REVIEW_REQUIRED", "severity": "low",
                                         "message": f"[기준 화면 승인 때부터 있던 차이] {msg} — 시안이 오래됐거나 알려진 차이"})
        out.append(r)
    return out


WHOLE_SCREEN_FRAC = 0.25  # 정상 이미지와 픽셀이 다른 비율이 이보다 크면 '화면 전체가 바뀜'(덮개·압축·저해상도 등)
WHOLE_SCREEN_PIXEL = 8


def whole_screen_change(run_dir: Path, masks: list[BBox], dpr: float) -> float | None:
    """오류 이미지(처리용 사본)와 정상 이미지가 픽셀 단위로 다른 비율(0~1). 정상 이미지가 없으면 None."""
    bp = run_dir / "baseline.png"
    if not bp.exists():
        return None
    with Image.open(run_dir / "original.png") as im:
        cur = im.convert("RGB")
    with Image.open(bp) as im:
        base = im.convert("RGB")
    if cur.size != base.size:
        cur = cur.resize(base.size, Image.BOX)
        dpr = dpr * base.width / Image.open(run_dir / "original.png").width
    diff = np.abs(np.asarray(cur, np.int16) - np.asarray(base, np.int16)).max(axis=2) > WHOLE_SCREEN_PIXEL
    for m in masks:
        diff[int(m.y * dpr):int((m.y + m.height) * dpr), int(m.x * dpr):int((m.x + m.width) * dpr)] = False
    return float(diff.mean())


def _baseline_color_guard(results: list[CheckResult], base_cap: Capture | None, cfg: ProjectConfig,
                          frac: float | None) -> list[CheckResult]:
    """정상 이미지가 있을 때 글자색 FAIL을 확정하는 추가 조건(2026-12-11 벤치마크 오탐 7건에서).
    1) 화면 대부분이 정상 이미지와 다르면(덮개·압축·저해상도) 색·글자 FAIL은 확인 필요로 — 추정값 자체가 틀어짐
    2) 같은 자리의 정상 이미지 추정 색과의 차이도 허용치를 넘어야 FAIL — 시안과의 차이가 경계값을 살짝 넘는 것은 확인 필요"""
    if base_cap is None:
        return results
    from autouiqa.checks.design import delta_e, parse_css_color
    tol = cfg.tolerances.color_delta_e
    out = []
    for r in results:
        if r.status == "FAIL" and frac is not None and frac > WHOLE_SCREEN_FRAC and r.check_id.startswith(("DESIGN-", "SPEC-")):
            r = r.model_copy(update={"status": "REVIEW_REQUIRED", "confidence": "low",
                                     "message": f"{r.message} — 화면 대부분({frac:.0%})이 정상 이미지와 다름(덮개·압축·저해상도 가능), 확정 안 함"})
        elif r.status == "FAIL" and r.check_id == "DESIGN-COLOR" and r.bbox is not None and r.actual:
            near = [e for e in base_cap.elements if e.bbox and _iou(e.bbox, r.bbox) >= 0.3 and e.styles.get("color")]
            if near:
                e = max(near, key=lambda e: _iou(e.bbox, r.bbox))
                ca, cb = parse_css_color(r.actual), parse_css_color(e.styles["color"])
                if ca and cb and delta_e(ca, cb) <= tol:
                    r = r.model_copy(update={"status": "REVIEW_REQUIRED", "confidence": "low",
                                             "message": f"{r.message} — 정상 이미지와의 색 차이 ΔE {delta_e(ca, cb):.1f}(허용치 {tol:g} 안), 경계값이라 확정 안 함"})
        out.append(r)
    return out


QUALITY_RULE = "입력 이미지의 JPEG 압축 정도(양자화 표)와 선명도(경계 계단 폭)를 잼 — 품질이 낮으면 픽셀 색·OCR 추정이 틀어져 결함을 확정하지 않음"


def _quality_guard(results: list[CheckResult], cap: Capture, rel: str, err_q: ImageQuality,
                   base_q: ImageQuality | None) -> list[CheckResult]:
    """오류 이미지나 정상 이미지의 품질이 낮으면 FAIL을 확인 필요로 낮춘다(2026-12-20, 벤치마크 JPEG·저해상도 오탐).
    정상 이미지 유무와 무관하게 오류 이미지 자체로 판단한다."""
    why = [f"오류 이미지: {r}" for r in err_q.reasons] + ([f"정상 이미지: {r}" for r in base_q.reasons] if base_q else [])
    if not why:
        return results + [make("IMAGE-QUALITY", QUALITY_RULE, cap, rel, "PASS", "이미지 품질 문제 없음(압축·흐림 기준 안)",
                               target="image-quality", severity="low")]
    note = "; ".join(why)
    out = [r.model_copy(update={"status": "REVIEW_REQUIRED", "confidence": "low",
                                "message": f"{r.message} — 이미지 품질이 낮아 확정 안 함({note})"})
           if r.status == "FAIL" else r for r in results]
    return out + [make("IMAGE-QUALITY", QUALITY_RULE, cap, rel, "REVIEW_REQUIRED",
                       f"이미지 품질 낮음 — {note}. 원본 캡처(PNG, 확대·압축 없이)를 받으면 다시 분석", target="image-quality",
                       severity="low", confidence="high")]


def _image_wording(r: CheckResult) -> CheckResult:
    """디자인 '알려진 차이' 문구를 이미지 분석에 맞게(여기서 기준은 승인한 기준 화면이 아니라 입력한 정상 이미지)."""
    m = r.message.replace("[기준 화면 승인 때부터 있던 차이]", "[정상 이미지에도 있던 차이]") \
        .replace("— 시안이 오래됐거나 알려진 차이", "— 시안이 오래됐거나 원래 다른 부분") \
        .replace("기준 화면 때", "정상 이미지에선").replace("기준 화면엔 없던 차이", "정상 이미지엔 없던 차이")
    return r if m == r.message else r.model_copy(update={"message": m})


def _iou(a: BBox, b: BBox) -> float:
    ix = max(0.0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))
    iy = max(0.0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))
    inter = ix * iy
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


def _cover(small: BBox, big: BBox) -> float:
    """small 넓이 중 big 안에 든 비율(작은 변화 영역이 글자 상자 안에 있는지)."""
    ix = max(0.0, min(small.x + small.width, big.x + big.width) - max(small.x, big.x))
    iy = max(0.0, min(small.y + small.height, big.y + big.height) - max(small.y, big.y))
    a = small.width * small.height
    return ix * iy / a if a > 0 else 0.0


def merge_same_spot(results: list[CheckResult], min_iou: float = 0.3) -> list[CheckResult]:
    """같은 자리의 시각 비교(VISUAL-DIFF) 확인 필요는 그 자리의 기획서·시안 결과와 같은 원인 → 따로 결함으로 세지 않고
    그 결과의 근거(BASELINE)로 붙인다. 겹치는 결과가 없으면 그대로 둔다(독립된 결함)."""
    anchors = [r for r in results if r.bbox is not None and r.status in ("FAIL", "REVIEW_REQUIRED", "SOURCE_CONFLICT")
               and r.check_id in ("SPEC-TEXT", "DESIGN-TEXT", "DESIGN-COLOR", "DESIGN-POSITION")]
    out, extra = [], {}
    for r in results:
        if r.check_id == "VISUAL-DIFF" and r.status == "REVIEW_REQUIRED" and r.bbox is not None:
            g = _grow(r.bbox, 2)
            hit = max(anchors, key=lambda a: _cover(g, a.bbox), default=None)
            if hit is not None and (_cover(g, hit.bbox) >= 0.5 or _iou(hit.bbox, g) >= min_iou):
                extra.setdefault(id(hit), []).append(Evidence(type="BASELINE", ref="visual-diff", quote=r.message))
                continue
        out.append(r)
    return [r.model_copy(update={"evidence": r.evidence + extra[id(r)]}) if id(r) in extra else r for r in out]


def regroup_same_cause(results: list[CheckResult]) -> list[CheckResult]:
    """같은 글자·같은 기대값·같은 실제값의 시안 차이(예: 목록의 '수정' 4개가 모두 같은 색으로 바뀜)는
    스타일 하나가 원인일 가능성이 커 한 결함(위치 여러 곳)으로 묶는다. 값이 하나라도 다르면 따로 둔다."""
    import hashlib as _h
    out = []
    for r in results:
        if r.check_id in ("DESIGN-COLOR", "DESIGN-TEXT") and r.status in ("FAIL", "REVIEW_REQUIRED") and r.actual:
            label = r.message.split("'")[1] if r.message.count("'") >= 2 else ""
            key = "|".join([r.check_id, r.screen_id, r.status, label, r.expected or "", r.actual])
            r = r.model_copy(update={"fingerprint": _h.sha1(key.encode("utf-8")).hexdigest()[:16]})
        out.append(r)
    return out


def _write_json(path: Path, obj) -> None:
    path.write_text(obj.model_dump_json(indent=1) if hasattr(obj, "model_dump_json") else json.dumps(obj, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def analyze_image(job: ImageJob, out_root: Path, ocr: OcrFn, run_id: str | None = None,
                  baseline_ocr: OcrFn | None = None) -> tuple[Path, CheckReport]:
    started = datetime.now().astimezone()
    run_id = run_id or started.strftime("img_%Y%m%d_%H%M%S")
    run_dir = out_root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    rel = "capture.json"
    refs, frame_w = _references(job)
    css_w = job.css_width or frame_w
    blocked = None
    try:
        validate_image(job.image)
    except ImageInputError as e:
        blocked = str(e)
    lines = None if blocked else ocr(job.image)
    cap = build_capture(image=job.image, run_dir=run_dir, screen_id=job.screen_id, screen_name=job.screen_name,
                        css_width=css_w, lines=lines, references=refs, masks_px=job.masks_px, meta=job.meta,
                        blocked=blocked)
    _write_json(run_dir / rel, cap)
    _write_json(run_dir / "image_meta.json", {"input": job.image.name, "sha256_input": None if blocked else
                                              hashlib.sha256(job.image.read_bytes()).hexdigest(),
                                              "css_width": css_w, "device_scale_factor": cap.viewport.device_scale_factor,
                                              "meta": job.meta.__dict__, "masks_px": job.masks_px,
                                              "baseline": job.baseline.name if job.baseline else None,
                                              "spec_files": [Path(f).name for f in job.spec_files],
                                              "spec_refs": job.spec_refs, "figma_node": job.figma_node})

    base_dir = None
    base_cap = None
    if not blocked and job.baseline and job.baseline.exists():
        try:
            validate_image(job.baseline)
            base_dir = run_dir / "_baseline_capture"
            tmp = base_dir / "_work"
            tmp.mkdir(parents=True)
            # 정상 이미지를 오류 이미지 크기에 맞춘 뒤 같은 방식으로 읽음 — 디자인 '알려진 차이'와 OCR 확인에 씀
            with Image.open(job.baseline) as im:
                bw, bh = im.size
            with Image.open(run_dir / "original.png") as im:
                ew, eh = im.size
            if abs(bh / bw - eh / ew) / (eh / ew) <= ASPECT_TOL:
                # 정상 이미지는 자기 크기 그대로 읽는다(키우면 글자색이 번짐). 같은 CSS 폭으로 좌표를 맞춤
                bl = (baseline_ocr or ocr)(job.baseline)
                base_cap = build_capture(image=job.baseline, run_dir=tmp, screen_id=job.screen_id,
                                         screen_name=job.screen_name, css_width=css_w or ew, lines=bl, references=refs,
                                         masks_px=[(round(x * bw / ew), round(y * bw / ew), round(w * bw / ew), round(h * bw / ew))
                                                   for x, y, w, h in job.masks_px], meta=job.meta)
                d = base_dir / job.screen_id
                d.mkdir(parents=True)
                _write_json(d / "image_image.capture.json", base_cap)
        except ImageInputError:
            base_cap = None
    cfg = _config(job, base_dir if base_cap else None)

    results: list[CheckResult] = []
    if cap.status != "OK":
        results.append(make("CAPTURE", "입력 이미지를 쓸 수 없으면 판정하지 않음", cap, rel, "BLOCKED",
                            f"분석 안 함: {cap.reason}", target="capture"))
    else:
        visual, changed = _visual(cap, base_cap, run_dir, rel, job, cfg)
        results += check_broken_text(cap, cfg, rel)
        results += _ocr_guard(_missing_guard(check_spec_text(cap, cfg, rel), job, changed, base_cap is not None, cap, rel),
                              changed, base_cap)
        design = [r for r in check_design(cap, cfg, rel) if r.check_id != "DESIGN-FONT"]
        design = [_image_wording(r) for r in _known_color_tolerance(design, base_cap, cfg, rel)]
        design = _missing_guard(design, job, changed, base_cap is not None, cap, rel)
        results += _ocr_guard(design, changed, base_cap)
        results += visual
        frac = whole_screen_change(run_dir, list(cap.masked_regions), cap.viewport.device_scale_factor)
        results = _baseline_color_guard(results, base_cap, cfg, frac)
        results = regroup_same_cause(merge_same_spot(results))
        err_q = assess_image_quality(job.image)
        base_q = assess_image_quality(job.baseline) if base_cap is not None else None
        results = _quality_guard(results, cap, rel, err_q, base_q)
        quality = {"error_image": err_q.as_dict(), "baseline": base_q.as_dict() if base_q else None}
        meta_p = run_dir / "image_meta.json"
        _write_json(meta_p, {**json.loads(meta_p.read_text(encoding="utf-8")), "quality": quality})
        results += _not_applicable(cap, rel)

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    cfg_json = cfg.model_dump_json()
    (run_dir / "analysis_config.json").write_text(cfg_json, encoding="utf-8")
    cfg_hash = hashlib.sha256(cfg_json.encode()).hexdigest()
    dur = round((datetime.now().astimezone() - started).total_seconds(), 2)
    manifest = RunManifest(run_id=run_id, project="image-analysis", config_sha256=cfg_hash, tool_version=__version__,
                           started_at=started.isoformat(timespec="seconds"), duration_sec=dur, captures=[rel],
                           counts={cap.status: 1})
    _write_json(run_dir / "run.json", manifest)
    report = CheckReport(run_id=run_id, config_sha256=cfg_hash, config_matches_run=True, tool_version=__version__,
                         created_at=datetime.now().astimezone().isoformat(timespec="seconds"), disabled_checks=[],
                         counts=counts, results=results)
    _write_json(run_dir / "checks.json", report)
    return run_dir, report
