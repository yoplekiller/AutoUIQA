"""오류 위치 표시 이미지 (Defect Image Analysis Phase 4, 2026-12-11).

원본 스크린샷은 열기만 하고, 표시는 새 파일에 그린다(AGENTS 5). 만들기 전에 원본 해시가 기록과 같은지 확인한다.
- annotated.png: 원본 위에 번호 상자(결함 빨강·확인 필요 주황·근거 충돌 보라). 번호표는 상자 **바깥**(위, 공간이 없으면 아래)에
  두어 결함 자리를 가리지 않고, 설명은 이미지 **아래** 별도 영역에 번호순으로 적는다.
- comparison.png: 정상 이미지가 있으면 [정상 | 오류(표시)], 없으면 [원본 | 표시].
- diff.png: 정상 이미지와 채널 차이가 임계값을 넘는 픽셀을 빨갛게(나머지는 흐린 회색) — 정상 이미지가 있을 때만.
- 좌표: CSS px(검사 결과) → 이미지 픽셀(× 배율) → 0~1 정규화(÷ 이미지 크기). 셋 다 defects.json에 저장.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from autouiqa.models import BBox, Capture
from autouiqa.report.evidence import sha256_of

COLORS = {"FAIL": (220, 38, 38), "REVIEW_REQUIRED": (234, 140, 0), "SOURCE_CONFLICT": (124, 58, 237)}
STATUS_KO = {"FAIL": "결함", "REVIEW_REQUIRED": "확인 필요", "SOURCE_CONFLICT": "근거 충돌"}
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]


@dataclass
class Mark:
    number: int
    status: str
    label: str  # 설명(한 줄)
    boxes: list[BBox]  # 같은 원인의 위치 여러 곳(없으면 빈 목록)


def _font(size: int) -> tuple[ImageFont.ImageFont, bool]:
    """(글꼴, 한글 가능 여부). 한글 글꼴이 없으면 기본 글꼴 + 설명은 ASCII만."""
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size), True
            except OSError:
                continue
    return ImageFont.load_default(), False


def to_pixels(b: BBox, dpr: float, size: tuple[int, int]) -> tuple[list[int], list[float]]:
    """CSS px 상자 → (이미지 픽셀 [x,y,w,h], 정규화 [x,y,w,h]). 이미지 밖으로 나간 부분은 잘라냄."""
    W, H = size
    x0, y0 = max(0.0, b.x * dpr), max(0.0, b.y * dpr)
    x1, y1 = min(float(W), (b.x + b.width) * dpr), min(float(H), (b.y + b.height) * dpr)
    if x1 <= x0 or y1 <= y0:
        return [], []
    px = [round(x0), round(y0), round(x1 - x0), round(y1 - y0)]
    return px, [round(px[0] / W, 5), round(px[1] / H, 5), round(px[2] / W, 5), round(px[3] / H, 5)]


def _ascii(s: str) -> str:
    return "".join(c if ord(c) < 128 else "?" for c in s)


def draw_annotated(src: Image.Image, marks: list[Mark], dpr: float) -> Image.Image:
    W, H = src.size
    scale = max(1.0, W / 400)  # 큰 캡처(3배율 등)에서도 선·글자가 보이게
    lw = max(2, round(2 * scale))
    fsize = max(12, round(12 * scale))
    font, korean = _font(fsize)
    tag_h = fsize + 6
    img = src.convert("RGB").copy()
    d = ImageDraw.Draw(img)
    placed: list[tuple[int, int, int, int]] = []
    for m, bbox in [(m, b) for m in marks for b in m.boxes]:
        px, _ = to_pixels(bbox, dpr, (W, H))
        if not px:
            continue
        x, y, w, h = px
        color = COLORS.get(m.status, (37, 99, 235))
        d.rectangle((x - lw, y - lw, x + w + lw - 1, y + h + lw - 1), outline=color, width=lw)
        text = str(m.number)
        tw = d.textlength(text, font=font) + 8
        # 번호표는 상자 바깥 위 → 공간 없으면 아래. 앞의 번호표와 겹치면 오른쪽으로 민다
        ty = y - lw - tag_h if y - lw - tag_h >= 0 else min(H - tag_h, y + h + lw)
        tx = max(0, min(W - tw, x - lw))
        for _ in range(20):
            box = (tx, ty, tx + tw, ty + tag_h)
            if not any(box[0] < p[2] and p[0] < box[2] and box[1] < p[3] and p[1] < box[3] for p in placed):
                break
            tx = min(W - tw, tx + tw + 2)
        placed.append((tx, ty, tx + tw, ty + tag_h))
        d.rectangle((tx, ty, tx + tw, ty + tag_h), fill=color)
        d.text((tx + 4, ty + 2), text, fill=(255, 255, 255), font=font)
    # 설명 영역(이미지 아래) — 결함 자리를 가리지 않게
    lines = []
    for m in marks:
        where = (f" ({len(m.boxes)}곳)" if len(m.boxes) > 1 else "") if m.boxes else (" (위치 없음)" if korean else " (no location)")
        label = f"{m.number}. [{STATUS_KO.get(m.status, m.status) if korean else m.status}] {m.label}{where}"
        lines.append(label if korean else _ascii(label))
    line_h = fsize + 8
    max_chars = max(20, int(W / (fsize * (1.0 if korean else 0.6))))
    wrapped = []
    for ln in lines:
        while len(ln) > max_chars:
            wrapped.append(ln[:max_chars])
            ln = "    " + ln[max_chars:]
        wrapped.append(ln)
    panel_h = (len(wrapped) + 1) * line_h if wrapped else 0
    out = Image.new("RGB", (W, H + panel_h), (255, 255, 255))
    out.paste(img, (0, 0))
    if wrapped:
        d2 = ImageDraw.Draw(out)
        d2.line((0, H, W, H), fill=(208, 215, 222), width=max(1, lw // 2))
        for i, ln in enumerate(wrapped):
            d2.text((8, H + line_h // 2 + i * line_h), ln, fill=(31, 35, 40), font=font)
    return out


def side_by_side(left: Image.Image, right: Image.Image, labels: tuple[str, str]) -> Image.Image:
    gap = 16
    h = max(left.height, right.height)
    out = Image.new("RGB", (left.width + gap + right.width, h + 28), (255, 255, 255))
    out.paste(left, (0, 28))
    out.paste(right, (left.width + gap, 28))
    font, korean = _font(16)
    d = ImageDraw.Draw(out)
    for x, t in ((4, labels[0]), (left.width + gap + 4, labels[1])):
        d.text((x, 4), t if korean else _ascii(t), fill=(0, 0, 0), font=font)
    return out


def diff_image(base: np.ndarray, cur: np.ndarray, threshold: int) -> Image.Image:
    h = min(base.shape[0], cur.shape[0])
    a, b = base[:h].astype(np.int16), cur[:h].astype(np.int16)
    changed = np.abs(a - b).max(axis=2) > threshold
    gray = (cur[:h].astype(np.float32).mean(axis=2) * 0.35 + 165).astype(np.uint8)
    out = np.stack([gray, gray, gray], axis=2)
    out[changed] = (220, 38, 38)
    return Image.fromarray(out)


def write_images(run_dir: Path, cap: Capture, marks: list[Mark], baseline: Path | None,
                 threshold: int) -> dict[str, str | None]:
    """annotated/comparison/diff 이미지를 만들고 {이름: 상대 경로 또는 None(이유는 note)}를 돌려준다."""
    shot = run_dir / (cap.screenshot or "")
    if not cap.screenshot or not shot.exists():
        return {"note": "원본 이미지 없음"}
    if sha256_of(shot) != cap.screenshot_sha256:
        return {"note": "원본 이미지 해시가 기록과 다름 — 표시 이미지 생성 안 함"}
    dpr = cap.viewport.device_scale_factor
    with Image.open(shot) as im:
        src = im.convert("RGB")
    ann = draw_annotated(src, marks, dpr)
    ann.save(run_dir / "annotated.png")
    out: dict[str, str | None] = {"annotated": "annotated.png", "comparison": "comparison.png", "diff": None}
    boxes_only = draw_annotated(src, [Mark(m.number, m.status, "", m.boxes) for m in marks if m.boxes], dpr)
    boxes_only = boxes_only.crop((0, 0, src.width, src.height))
    if baseline is not None and baseline.exists():
        with Image.open(baseline) as im:
            base = im.convert("RGB")
        if base.size != src.size:
            base = base.resize(src.size, Image.LANCZOS)  # 표시용(나란히 보기)일 뿐 비교는 검사에서 이미 함
        side_by_side(base, boxes_only, ("정상 이미지", "오류 이미지(표시)")).save(run_dir / "comparison.png")
        diff_image(np.asarray(base), np.asarray(src), threshold).save(run_dir / "diff.png")
        out["diff"] = "diff.png"
    else:
        side_by_side(src, boxes_only, ("원본", "표시")).save(run_dir / "comparison.png")
    return out
