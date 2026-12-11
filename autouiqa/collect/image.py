"""이미지 수집기 — 사람이 캡처한 오류 스크린샷을 Capture로 바꾼다 (Defect Image Analysis, 2026-12-11).

Android 수집기(Phase 6)가 uiautomator 계층을 Capture로 바꿔 기존 검사를 쓰는 것과 같은 방식.
이미지에서 얻을 수 있는 것은 글자(OCR)·위치·글자색·배경색뿐이다.
DOM 스타일·폼·접근성·콘솔·네트워크는 없으므로, 그런 값이 필요한 검사는 "이미지로 확인 불가"로 남긴다.

원칙
- 원본 파일은 열기만 하고 바이트 그대로 `input/`에 복사(sha256 기록). 처리용 `original.png`는 별도 파일.
- 확장자·실제 형식·크기를 검사해 맞지 않으면 BLOCKED(이유 기록). 추측해서 진행하지 않음.
- 좌표: 이미지 픽셀 ÷ 배율(dpr) = CSS px. 배율 = 이미지 폭 ÷ 기준 폭(시안 폭·입력값, 없으면 1).
- 띄어쓰기는 OCR이 안정적으로 읽지 못함 → 기준 문구(기획서·시안)와 띄어쓰기만 다르면 기준 문구로 맞춤(검사 범위에서 띄어쓰기 제외).
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError

from autouiqa.models import BBox, Capture, Element, ViewportInfo
from autouiqa.ocr import OcrLine

ALLOWED = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}
MAGIC = {"PNG": b"\x89PNG\r\n\x1a\n", "JPEG": b"\xff\xd8\xff"}
MAX_BYTES = 30 * 1024 * 1024
MIN_SIDE, MAX_SIDE = 50, 20000


class ImageInputError(Exception):
    """BLOCKED 사유 — 분석을 시작하지 않는다."""


def validate_image(path: Path, max_bytes: int = MAX_BYTES) -> str:
    """파일 검사 → 실제 형식("PNG"/"JPEG"). 문제가 있으면 ImageInputError(사유)."""
    if not path.exists() or not path.is_file():
        raise ImageInputError(f"파일 없음: {path.name}")
    ext = path.suffix.lower()
    if ext not in ALLOWED:
        raise ImageInputError(f"지원하지 않는 확장자 {ext or '(없음)'} — PNG·JPG·JPEG만")
    size = path.stat().st_size
    if size == 0:
        raise ImageInputError("빈 파일(0바이트)")
    if size > max_bytes:
        raise ImageInputError(f"파일이 너무 큼({size / 1024 / 1024:.1f}MB > {max_bytes / 1024 / 1024:.0f}MB)")
    head = path.read_bytes()[:8]
    real = next((fmt for fmt, magic in MAGIC.items() if head.startswith(magic)), None)
    if real is None:
        raise ImageInputError("파일 내용이 PNG·JPEG가 아님(확장자만 바꾼 파일일 수 있음)")
    if real != ALLOWED[ext]:
        raise ImageInputError(f"확장자({ext})와 실제 형식({real})이 다름")
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            im.load()  # verify는 잘린 데이터를 못 잡는 경우가 있어 실제로 한 번 디코딩
            w, h = im.size
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise ImageInputError(f"이미지가 손상됨(디코딩 실패: {type(e).__name__})") from e
    if min(w, h) < MIN_SIDE or max(w, h) > MAX_SIDE:
        raise ImageInputError(f"이미지 크기 {w}×{h}px — 지원 범위({MIN_SIDE}~{MAX_SIDE}px) 밖")
    return real


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ── 색 추정 ──
def _rgb(c) -> str:
    return f"rgb({int(c[0])}, {int(c[1])}, {int(c[2])})"


def estimate_colors(arr: np.ndarray, box: tuple[int, int, int, int]) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
    """글자 상자(이미지 px) 안에서 (글자색, 배경색). 배경 = 상자 테두리 줄에서 가장 흔한 색,
    글자색 = 배경과 RGB 거리가 최대치의 95% 이상인 픽셀의 중앙값(가장자리 번짐 색은 빠짐).
    2026-12-11 보정: 먹은만큼 6화면 글자 113개를 DOM 계산 색과 비교 — 채널 최대차·85% 기준은 ΔE 중앙값 4.1/p95 18.6,
    RGB 거리·95% 기준은 중앙값 0.0/p90 5.3/p95 9.5(같은 앱 측정이라 일반화 주의)."""
    x0, y0, x1, y1 = box
    H, W, _ = arr.shape
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    sub = arr[y0:y1, x0:x1].reshape(-1, 3).astype(float)
    border = np.concatenate([arr[y0, x0:x1], arr[y1 - 1, x0:x1], arr[y0:y1, x0], arr[y0:y1, x1 - 1]]).astype(int)
    vals, counts = np.unique(border, axis=0, return_counts=True)
    bg = vals[counts.argmax()]
    dist = np.sqrt(((sub - bg) ** 2).sum(axis=1))
    if dist.max() < 30:
        return None  # 글자와 배경이 구분되지 않음(읽은 글자가 아닐 수 있음)
    fg = np.median(sub[dist >= dist.max() * 0.95], axis=0)
    return tuple(int(v) for v in fg), tuple(int(v) for v in bg)


# OCR이 비슷한 모양으로 읽는 기호 — 기준 문구와 맞출 때만 같게 본다(화면 글자 자체를 고치지 않음)
_LOOKALIKE = str.maketrans({"•": "·", "∙": "·", "・": "·", "‧": "·", "ㆍ": "·"})


def _despace(s: str) -> str:
    return re.sub(r"\s+", "", s).translate(_LOOKALIKE)


def snap_spacing(text: str, references: list[str]) -> str:
    """OCR 글자가 기준 문구와 띄어쓰기·비슷한 점 기호(• ·)만 다르면 기준 문구로(OCR이 안정적으로 구분 못 함)."""
    d = _despace(text)
    for ref in references:
        if ref and _despace(ref) == d:
            return ref
    return text


@dataclass
class ImageMeta:
    """사람이 입력한 정보 — 없으면 None이고 리포트에 '미확인'. 추측하지 않는다."""
    os: str | None = None
    browser: str | None = None
    device: str | None = None
    resolution: str | None = None
    environment: str | None = None
    app_version: str | None = None
    description: str | None = None
    steps: list[str] = field(default_factory=list)
    preconditions: str | None = None


def ocr_elements(lines: list[OcrLine], arr: np.ndarray, dpr: float, masks_px: list[tuple[int, int, int, int]],
                 references: list[str]) -> list[Element]:
    out = []
    for ln in lines:
        x, y, w, h = ln.bbox
        cx, cy = x + w / 2, y + h / 2
        if any(mx <= cx <= mx + mw and my <= cy <= my + mh for mx, my, mw, mh in masks_px):
            continue  # 가린 영역(개인정보 등)의 글자는 쓰지 않음
        text = snap_spacing(ln.text.strip(), references)
        if not text:
            continue
        styles = {}
        col = estimate_colors(arr, (int(x), int(y), int(x + w + 1), int(y + h + 1)))
        if col:
            styles = {"color": _rgb(col[0]), "backgroundColor": _rgb(col[1])}
        bb = BBox(x=x / dpr, y=y / dpr, width=w / dpr, height=h / dpr)
        out.append(Element(idx=len(out), tag="ocr-text", text=text, selector=f"ocr:{len(out)}", bbox=bb, visible=True,
                           scroll={}, styles=styles, text_rects=[bb]))
    return out


def paint_masks(img, masks_px) -> None:
    """민감정보 영역(이미지 픽셀 x,y,w,h)을 검게 칠한다(제자리 수정 — 처리용 사본에만 쓴다)."""
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    for x, y, w, h in masks_px or []:
        if w > 0 and h > 0:
            d.rectangle((x, y, x + w - 1, y + h - 1), fill=(0, 0, 0))


def build_capture(*, image: Path, run_dir: Path, screen_id: str, screen_name: str, css_width: float | None,
                  lines: list[OcrLine] | None, references: list[str], masks_px: list[tuple[int, int, int, int]],
                  meta: ImageMeta, blocked: str | None = None) -> Capture:
    """run_dir에 input/원본 복사 + original.png 만들고 Capture 반환(검사는 하지 않음)."""
    started = datetime.now().astimezone()
    inp = run_dir / "input"
    inp.mkdir(parents=True, exist_ok=True)
    common = dict(screen_id=screen_id, screen_name=screen_name, url=f"file:{image.name}", browser="image",
                  browser_version=None, platform=meta.os or "미확인", emulated=False,
                  started_at=started.isoformat(timespec="seconds"))
    if blocked:
        return Capture(**common, viewport=ViewportInfo(name="image", width=1, height=1, device_scale_factor=1, is_mobile=False),
                       status="BLOCKED", reason=blocked, duration_sec=0.0)
    shutil.copy2(image, inp / f"original{image.suffix.lower()}")  # 바이트 그대로
    with Image.open(image) as im:
        rgb = im.convert("RGB")
    paint_masks(rgb, masks_px)  # 처리용 사본만 가림 — input/ 원본은 그대로. 이후 증빙·표시 이미지·AI 전송은 모두 이 사본에서
    rgb.save(run_dir / "original.png")
    arr = np.asarray(rgb)
    H, W = arr.shape[:2]
    dpr = W / css_width if css_width else 1.0
    els = ocr_elements(lines or [], arr, dpr, masks_px, references)
    masked = [BBox(x=x / dpr, y=y / dpr, width=w / dpr, height=h / dpr) for x, y, w, h in masks_px]
    vp = ViewportInfo(name="image", width=round(W / dpr), height=round(H / dpr), device_scale_factor=dpr, is_mobile=False)
    return Capture(**common, viewport=vp, status="OK", screenshot="original.png",
                   screenshot_sha256=sha256_file(run_dir / "original.png"), masked_regions=masked, elements=els,
                   duration_sec=round((datetime.now().astimezone() - started).total_seconds(), 2))
