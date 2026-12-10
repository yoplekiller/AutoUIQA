"""증빙 표시 이미지 (Phase 1-4, 2026-12-10).

원본 스크린샷은 절대 수정하지 않는다(AGENTS 5). 원본을 읽어 결함 주변을 잘라낸 **새 파일**에 박스를 그린다.
- 만들기 전에 원본 sha256이 수집 때 기록과 같은지 확인 — 다르면 증빙을 만들지 않고 이유를 남긴다.
- bbox는 CSS px, 스크린샷은 기기 픽셀 → device_pixel_ratio를 곱한다.
- 박스가 스크린샷 밖이면(화면 이탈 결함 등) 잘라낼 수 없어 이유만 남긴다.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from autouiqa.models import Capture, CheckResult

PAD_CSS = 120  # 결함 주변 맥락(CSS px)
MAX_W_CSS = 900  # 너무 큰 요소는 잘라낸 이미지 폭 제한
COLORS = {"FAIL": (220, 38, 38), "REVIEW_REQUIRED": (234, 140, 0), "SOURCE_CONFLICT": (124, 58, 237)}


@dataclass
class EvidenceImage:
    path: str | None  # run 폴더 기준 상대 경로
    note: str | None = None  # 못 만든 이유 등


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _baseline_crop(result: CheckResult, box, rect, color, width):
    """VISUAL-DIFF 결과면 기준 화면에서 같은 자리를 잘라 같은 박스를 그린다(기준 파일도 열기만)."""
    if result.check_id != "VISUAL-DIFF":
        return None
    ref = next((ev.ref for ev in result.evidence if ev.type == "BASELINE"), None)
    if not ref or not Path(ref).exists():
        return None
    with Image.open(ref) as src:
        if box[0] >= src.width or box[1] >= src.height:
            return None
        crop = src.convert("RGB").crop(box)
    ImageDraw.Draw(crop).rectangle(rect, outline=color, width=width)
    return crop


def make_evidence(run_dir: Path, cap: Capture, result: CheckResult, out_rel: str,
                  _verified: dict[str, bool] | None = None) -> EvidenceImage:
    if not cap.screenshot:
        return EvidenceImage(None, "스크린샷 없음")
    shot = run_dir / cap.screenshot
    if not shot.exists():
        return EvidenceImage(None, "스크린샷 파일 없음")
    cache = _verified if _verified is not None else {}
    if cap.screenshot not in cache:
        cache[cap.screenshot] = sha256_of(shot) == cap.screenshot_sha256
    if not cache[cap.screenshot]:
        return EvidenceImage(None, "원본 스크린샷 해시가 수집 때와 다름 — 증빙 생성 안 함")
    if result.bbox is None:
        return EvidenceImage(None, "위치 정보 없는 결과(페이지 단위)")

    dpr = cap.document.device_pixel_ratio if cap.document else cap.viewport.device_scale_factor
    with Image.open(shot) as src:
        W, H = src.size
        b = result.bbox
        x0, y0 = b.x * dpr, b.y * dpr
        x1, y1 = (b.x + b.width) * dpr, (b.y + b.height) * dpr
        if x0 >= W or y0 >= H or x1 <= 0 or y1 <= 0:
            return EvidenceImage(None, "요소가 스크린샷 범위 밖에 있음(전체 스크린샷 참고)")
        pad = PAD_CSS * dpr
        cx0, cy0 = max(0, int(x0 - pad)), max(0, int(y0 - pad))
        cx1 = min(W, int(min(x1, x0 + MAX_W_CSS * dpr) + pad))
        cy1 = min(H, int(min(y1, y0 + MAX_W_CSS * dpr) + pad))
        crop = src.convert("RGB").crop((cx0, cy0, cx1, cy1))  # crop은 새 이미지 — 원본 파일은 열기만 함
    draw = ImageDraw.Draw(crop)
    color = COLORS.get(result.status, (37, 99, 235))
    width = max(2, int(2 * dpr))
    rect = (max(0, x0 - cx0 - width), max(0, y0 - cy0 - width),
            min(crop.width - 1, x1 - cx0 + width), min(crop.height - 1, y1 - cy0 + width))
    draw.rectangle(rect, outline=color, width=width)
    base = _baseline_crop(result, (cx0, cy0, cx1, cy1), rect, color, width)
    if base is not None:  # 시각 회귀: 왼쪽 기준 화면, 오른쪽 이번 화면
        gap = 12
        both = Image.new("RGB", (base.width + gap + crop.width, max(base.height, crop.height)), (255, 255, 255))
        both.paste(base, (0, 0))
        both.paste(crop, (base.width + gap, 0))
        d2 = ImageDraw.Draw(both)
        for x, label in ((4, "BASELINE"), (base.width + gap + 4, "CURRENT")):
            d2.rectangle((x - 2, 2, x + 58, 16), fill=(255, 255, 255))
            d2.text((x, 4), label, fill=(0, 0, 0))
        crop = both
    out = run_dir / out_rel
    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out)
    return EvidenceImage(out_rel)
