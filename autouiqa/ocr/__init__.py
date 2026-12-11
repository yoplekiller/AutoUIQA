"""OCR — 스크린샷에서 글자와 위치를 읽는다 (Defect Image Analysis, 2026-12-11).

엔진은 교체 가능: `windows`(Windows 내장 OCR, 설치·비용 없음, 로컬 실행) / `fake`(JSON 파일 — 테스트·CI용).
외부로 이미지를 보내지 않는다. 좌표는 모두 **원본 이미지 픽셀** 기준.

작은 글자를 잘 읽도록 이미지를 키워서 읽는다(360px 화면 기준 3배: 2026-12-11 시험에서 1배 24줄 중 오독·누락 다수 → 3배 22줄 정확).
키운 이미지는 임시 파일이고 원본은 열기만 한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

SCRIPT = Path(__file__).with_name("windows_ocr.ps1")
MAX_DIM = 10000  # Windows OCR 최대 이미지 크기
TARGET_WIDTH = 1080  # 이 폭에 가깝게 키워서 읽음(작은 글자 오독 방지)


class OcrError(RuntimeError):
    pass


@dataclass
class OcrWord:
    text: str
    x: float
    y: float
    w: float
    h: float


@dataclass
class OcrLine:
    text: str
    words: list[OcrWord] = field(default_factory=list)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        x0 = min(w.x for w in self.words); y0 = min(w.y for w in self.words)
        x1 = max(w.x + w.w for w in self.words); y1 = max(w.y + w.h for w in self.words)
        return x0, y0, x1 - x0, y1 - y0


def upscale_factor(width: int, height: int) -> float:
    s = max(1.0, min(3.0, TARGET_WIDTH / max(width, 1)))
    return min(s, MAX_DIM / max(width, height, 1))


def _parse(data: dict, scale: float) -> list[OcrLine]:
    lines = []
    for ln in data.get("lines") or []:
        words = [OcrWord(w["t"], w["x"] / scale, w["y"] / scale, w["w"] / scale, w["h"] / scale) for w in ln.get("words") or []]
        if words:
            lines.append(OcrLine(ln.get("text") or " ".join(w.text for w in words), words))
    return lines


def windows_ocr(image: Path, lang: str = "ko", timeout: int = 120) -> list[OcrLine]:
    if os.name != "nt":
        raise OcrError("Windows 내장 OCR은 Windows에서만 쓸 수 있음(ocr.engine: fake로 시험 가능)")
    with Image.open(image) as im:
        im = im.convert("RGB")
        scale = upscale_factor(im.width, im.height)
        with tempfile.TemporaryDirectory(prefix="autouiqa_ocr_", ignore_cleanup_errors=True) as d:
            tmp = Path(d) / "ocr.png"
            (im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS) if scale != 1 else im).save(tmp)
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
                                "-Path", str(tmp), "-Lang", lang], capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise OcrError("Windows OCR 실패: " + r.stderr.decode("utf-8", "replace")[-300:])
    try:
        data = json.loads(r.stdout.decode("utf-8-sig"))
    except ValueError as e:
        raise OcrError(f"Windows OCR 결과를 읽을 수 없음: {e}") from e
    return _parse(data, scale)


def fake_ocr(path: Path) -> list[OcrLine]:
    """테스트용: {"lines":[{"text":..,"words":[{"t","x","y","w","h"}]}]} — 원본 픽셀 좌표."""
    return _parse(json.loads(Path(path).read_text(encoding="utf-8")), 1.0)
