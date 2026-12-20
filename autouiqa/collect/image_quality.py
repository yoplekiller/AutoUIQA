"""입력 이미지 품질 감지 — JPEG 압축 정도와 흐림(저해상도를 키운 이미지) (2026-12-20).

왜: 2026-12-11 벤치마크에서 남은 FAIL 오탐 2건이 JPEG 품질 20, 40%로 줄였다 키운 저해상도 이미지였다.
압축·흐림으로 글자색 추정이 틀어지는데(예: #F04452 → #FFECFF), 정상 이미지와 다른 픽셀 비율은 6~13%라
실제 결함 이미지와 구분되지 않았다. 그래서 정상 이미지와 비교하지 않고 오류 이미지 자체의 품질을 본다.

- JPEG 품질: 파일의 양자화 표를 libjpeg 표준 표와 견줘 추정한다(IJG 품질 공식의 역산). 추측 아님, 파일에 적힌 값.
- 선명도: 대비가 큰 경계(3px 거리 밝기 차 > 60)에서 '한 칸 최대 계단 ÷ 3px 차이'의 중앙값.
  선명한 화면은 경계가 1px 안에서 바뀌어 1에 가깝고, 줄였다 키운 이미지는 경계가 퍼져 낮아진다.
  보정(실제 캡처 9장): 웹 캡처 0.86~1.00, 실기기 폰(1080×2400) 0.73 / 80%로 줄였다 키움 0.54~0.63, 40% 0.41~0.44.
- 경계가 너무 적으면(빈 화면) 선명도를 재지 않는다(None) — '낮음'으로 몰지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

# libjpeg 표준 밝기 양자화 표(품질 50) — 합만 쓰므로 순서(지그재그/자연)와 무관
_STD_LUMA_SUM = sum([
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
])

JPEG_LOW_QUALITY = 60   # 추정 품질이 이보다 낮으면 '품질 낮음'
SHARPNESS_MIN = 0.66    # 선명도가 이보다 낮으면 '흐림'(실기기 0.73과 줄였다 키운 최대 0.63 사이)
EDGE_CONTRAST = 60
MIN_EDGES = 200


@dataclass
class ImageQuality:
    format: str | None
    jpeg_quality: int | None
    sharpness: float | None
    edges: int
    reasons: list[str] = field(default_factory=list)

    @property
    def low(self) -> bool:
        return bool(self.reasons)

    def as_dict(self) -> dict:
        return {"format": self.format, "jpeg_quality": self.jpeg_quality,
                "sharpness": None if self.sharpness is None else round(self.sharpness, 3),
                "edges": self.edges, "low": self.low, "reasons": self.reasons}


def jpeg_quality(path: Path) -> int | None:
    """JPEG 파일의 양자화 표로 IJG 품질(1~100)을 추정. JPEG가 아니거나 표가 없으면 None."""
    with Image.open(path) as im:
        if im.format != "JPEG":
            return None
        tables = getattr(im, "quantization", None) or {}
    if 0 not in tables:
        return None
    scale = sum(tables[0]) * 100 / _STD_LUMA_SUM  # 품질 50일 때 100
    if scale <= 0:
        return None
    q = 5000 / scale if scale > 100 else (200 - scale) / 2
    return int(round(min(100, max(1, q))))


def sharpness(img: Image.Image) -> tuple[float | None, int]:
    g = np.asarray(img.convert("L"), np.float32)
    if g.shape[1] < 4:
        return None, 0
    step = np.abs(np.diff(g, axis=1))
    widest = np.maximum(np.maximum(step[:, :-2], step[:, 1:-1]), step[:, 2:])
    d3 = np.abs(g[:, 3:] - g[:, :-3])
    m = d3 > EDGE_CONTRAST
    n = int(m.sum())
    if n < MIN_EDGES:
        return None, n
    return float(np.median(widest[m] / d3[m])), n


def assess_image_quality(path: Path) -> ImageQuality:
    with Image.open(path) as im:
        fmt = im.format
        sh, n = sharpness(im)
    q = jpeg_quality(path) if fmt == "JPEG" else None
    reasons = []
    if q is not None and q < JPEG_LOW_QUALITY:
        reasons.append(f"JPEG 압축이 강함(추정 품질 {q}, 기준 {JPEG_LOW_QUALITY} 미만) — 글자 주변 색이 번짐")
    if sh is not None and sh < SHARPNESS_MIN:
        reasons.append(f"흐림(선명도 {sh:.2f}, 기준 {SHARPNESS_MIN:g} 미만) — 작은 이미지를 키웠거나 확대·블러된 캡처일 수 있음")
    return ImageQuality(format=fmt, jpeg_quality=q, sharpness=sh, edges=n, reasons=reasons)
