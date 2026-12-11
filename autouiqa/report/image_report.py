"""오류 이미지 분석 결과 마무리 — 결함 묶음 + 위치 표시 이미지 + 좌표 (Defect Image Analysis Phase 4, 2026-12-11).

기존 build_report(report.html·defects.json)를 그대로 쓰고, 이미지 분석에만 필요한 것을 더한다.
- 결함마다 번호(annotated.png의 번호와 같음)와 위치: CSS px, 이미지 픽셀, 0~1 정규화
- annotated.png · comparison.png · diff.png
"""

from __future__ import annotations

import json
from pathlib import Path

from autouiqa.models import Capture, CheckReport
from autouiqa.report.annotate import Mark, to_pixels, write_images
from autouiqa.report.build import build_report
from autouiqa.report.markdown import write_report_md


def finalize_image_report(run_dir: Path) -> dict:
    html_path, defects = build_report(run_dir)
    cap = Capture.model_validate_json((run_dir / "capture.json").read_text(encoding="utf-8"))
    report = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    meta = json.loads((run_dir / "image_meta.json").read_text(encoding="utf-8"))
    boxes_by_fp: dict[str, list] = {}
    for r in report.results:
        if r.bbox is not None and r.status in ("FAIL", "REVIEW_REQUIRED", "SOURCE_CONFLICT"):
            boxes_by_fp.setdefault(r.fingerprint, []).append(r.bbox)
    marks, locs = [], {}
    size = (0, 0)
    if cap.status == "OK":
        from PIL import Image
        with Image.open(run_dir / cap.screenshot) as im:
            size = im.size
    dpr = cap.viewport.device_scale_factor
    for n, d in enumerate(defects, 1):
        boxes = boxes_by_fp.get(d.fingerprint, [])
        marks.append(Mark(n, d.status, f"{d.check_id} {d.title}"[:160], boxes))
        places = []
        for b in boxes:
            px, norm = to_pixels(b, dpr, size) if size[0] else ([], [])
            places.append({"bbox_css": b.model_dump(), "bbox_px": px or None, "bbox_norm": norm or None})
        locs[d.defect_id] = {"number": n, "places": places}
    images: dict = {"note": "입력 이미지를 쓸 수 없어 표시 이미지 없음"}
    if cap.status == "OK":
        base = run_dir / "baseline.png" if (run_dir / "baseline.png").exists() else None
        images = write_images(run_dir, cap, marks, base, threshold=24)
    data = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))
    for item in data["defects"]:
        item["location"] = locs.get(item["defect_id"])
    data["image"] = {"input": meta.get("input"), "sha256_input": meta.get("sha256_input"),
                     "size_px": list(size) if size[0] else None, "device_scale_factor": dpr,
                     "files": {k: v for k, v in images.items() if k != "note"}, "note": images.get("note")}
    (run_dir / "defects.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    md = write_report_md(run_dir)
    if images.get("annotated"):  # report.html 위쪽에 전체 표시 이미지(결함 번호 = 카드 순서)
        html = html_path.read_text(encoding="utf-8")
        figs = "".join(f'<figure><a href="{v}"><img src="{v}" alt="{k}"></a><figcaption>{k}</figcaption></figure>'
                       for k, v in images.items() if k != "note" and v)
        html = html.replace("<h2>결함·근거 충돌·확인 필요</h2>",
                            f'<h2>오류 위치 표시</h2><div class="occ">{figs}</div>\n<h2>결함·근거 충돌·확인 필요</h2>', 1)
        html_path.write_text(html, encoding="utf-8")
    return {"html": html_path, "md": md, "defects": defects, "images": images}
