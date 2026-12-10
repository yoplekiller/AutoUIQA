"""DefectLens 형식 내보내기 (Phase 5, 2026-12-10).

DefectLens 보관 폴더와 같은 구성으로 결함 발생(occurrence)마다 폴더 하나:
    original.png      원본 스크린샷 바이트 그대로(수집 때 해시와 같을 때만)
    edited.png        원본 위에 결함 박스를 그린 새 이미지
    annotations.json  편집 가능한 표시 — DefectLens Annotation 모양(원본 픽셀 좌표, kind=rect)
    meta.json         해시·크기·시각·티켓(결함 번호)·메모 + autouiqa 출처 정보

- DefectLens 레포는 고치지 않는다. DefectLens에는 아직 "보관 폴더 열기" 기능이 없어 형식만 맞춘 것.
- source: 시각 회귀는 "diff"(DefectLens의 비교 표시와 같은 뜻), 그 밖의 규칙 검사는 "rule"
  (DefectLens Annotation.source 타입에 아직 없는 값 — 열기 기능을 만들 때 추가 필요, docs에 기록).
- 기존 폴더는 덮어쓰지 않는다.
"""

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

from autouiqa import __version__
from autouiqa.models import Capture, CheckReport

COLOR = {"FAIL": "#ef4444", "SOURCE_CONFLICT": "#a855f7", "REVIEW_REQUIRED": "#f59e0b"}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _img_meta(p: Path) -> dict:
    with Image.open(p) as im:
        w, h = im.size
    return {"file": p.name, "format": "png", "width": w, "height": h, "size_bytes": p.stat().st_size, "sha256": _sha(p)}


def export_defectlens(run_dir: Path, out_dir: Path, statuses: set[str]) -> list[Path]:
    report = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    defects = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))["defects"]
    by_fp: dict[tuple, object] = {}
    for r in report.results:  # 결함 발생마다 위치(bbox)는 개별 결과에 있음
        by_fp.setdefault((r.fingerprint, r.browser, r.viewport), r)
    now = datetime.now()
    written = []
    for d in defects:
        if d["status"] not in statuses:
            continue
        for o in d["occurrences"]:
            r = by_fp.get((d["fingerprint"], o["browser"], o["viewport"]))
            cap = Capture.model_validate_json((run_dir / o["capture"]).read_text(encoding="utf-8"))
            if not cap.screenshot:
                continue
            shot = run_dir / cap.screenshot
            if not shot.exists() or _sha(shot) != cap.screenshot_sha256:
                continue  # 원본이 바뀌었으면 내보내지 않음
            target = out_dir / f"{now:%Y%m%d_%H%M%S}_{report.run_id}_{d['defect_id']}_{o['browser']}_{o['viewport']}"
            target.mkdir(parents=True, exist_ok=False)
            original = target / "original.png"
            shutil.copyfile(shot, original)
            dpr = cap.document.device_pixel_ratio if cap.document else cap.viewport.device_scale_factor
            with Image.open(shot) as src:
                W = src.width
                edited_img = src.convert("RGB")
            stroke = max(3, round(W / 250))
            font = max(18, round(W / 30))
            anns = []
            if r is not None and r.bbox is not None:
                b = r.bbox
                x, y, w, h = b.x * dpr, b.y * dpr, b.width * dpr, b.height * dpr
                color = COLOR.get(d["status"], "#ef4444")
                ImageDraw.Draw(edited_img).rectangle((x, y, x + w, y + h), outline=color, width=stroke)
                anns.append({
                    "id": f"autouiqa-{d['defect_id']}", "kind": "rect",
                    "x": round(x, 1), "y": round(y, 1), "width": round(w, 1), "height": round(h, 1),
                    "color": color, "strokeWidth": stroke, "fontSize": font,
                    "text": f"[{d['defect_id']} {d['check_id']}] {o['message']}"[:500],
                    "source": "diff" if d["check_id"] == "VISUAL-DIFF" else "rule",
                })
            edited = target / "edited.png"
            edited_img.save(edited)
            (target / "annotations.json").write_text(json.dumps(anns, ensure_ascii=False, indent=2), encoding="utf-8")
            meta = {
                "app_version": f"autouiqa {__version__}",
                "created_at": now.isoformat(timespec="seconds"),
                "ticket": d["defect_id"],
                "note": d["title"][:500],
                "source_name": f"{cap.screen_id}_{o['browser']}_{o['viewport']}.png",
                "edited": True,
                "crop": None,
                "original": _img_meta(original),
                "edited_image": _img_meta(edited),
                # 실기기 정보는 모름 — 추측하지 않음(DefectLens 규칙과 같음)
                "device": {"os": None, "model": None, "os_version": None, "app_version": None},
                "autouiqa": {
                    "run_id": report.run_id, "defect_id": d["defect_id"], "status": d["status"],
                    "check_id": d["check_id"], "severity": d["severity"], "screen_id": d["screen_id"],
                    "browser": o["browser"], "browser_version": cap.browser_version, "viewport": o["viewport"],
                    "platform": cap.platform, "emulated": cap.emulated, "url": o["url"],
                    "expected": d.get("expected"), "actual": o.get("actual"),
                    "requirement_ids": d.get("requirement_ids", []), "tc_ids": d.get("tc_ids", []),
                    "original_sha256_at_capture": cap.screenshot_sha256,
                },
            }
            (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            written.append(target)
    return written
