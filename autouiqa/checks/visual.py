"""시각 회귀 (Phase 3-1, 2026-12-10): 사람이 승인한 기준 화면과 이번 스크린샷을 픽셀로 비교.

원칙
1) 바뀐 영역은 REVIEW_REQUIRED — 기준과 다르다는 사실만 확실하고, 의도된 변경인지는 사람이 판단.
2) 기준 화면이 없거나, OS(글꼴 렌더링)·화면 폭이 다르면 NOT_APPLICABLE(비교 자체가 의미 없음).
3) 작은 렌더링 잡음은 무시: 채널 차이가 임계값 이하인 픽셀, 바뀐 픽셀이 아주 적은 칸, 너무 작은 영역.
4) 촬영 때 가린 영역(masks)은 이번·기준 어느 쪽 것이든 비교에서 뺀다.
5) 기준 화면 승인(approve)은 원본 해시가 수집 때와 같을 때만, 기존 기준은 덮어쓰지 않고 이력으로 옮김.
"""

import json
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from autouiqa.checks.rules import make
from autouiqa.config import ProjectConfig
from autouiqa.models import BBox, Capture, CheckResult, Evidence, RunManifest

RULE = "승인된 기준 화면과 픽셀 비교 — 바뀐 영역은 의도된 변경인지 사람이 확인"
BLOCK = 8  # 기기 픽셀 단위 칸 크기
MIN_PIXELS_IN_BLOCK = 2  # 칸 안에 바뀐 픽셀이 이보다 적으면 잡음
MAX_REGIONS = 10


def baseline_paths(base_dir: Path, screen_id: str, browser: str, viewport: str) -> tuple[Path, Path]:
    stem = base_dir / screen_id / f"{browser}_{viewport}"
    return stem.with_suffix(".png"), stem.with_suffix(".json")


@dataclass
class Region:
    x: float
    y: float
    width: float
    height: float
    pixels: int  # 바뀐 기기 픽셀 수


def _mask_out(changed: np.ndarray, regions: list[BBox], dpr: float) -> None:
    h, w = changed.shape
    for r in regions:
        x0, y0 = max(0, int(r.x * dpr)), max(0, int(r.y * dpr))
        x1, y1 = min(w, int((r.x + r.width) * dpr) + 1), min(h, int((r.y + r.height) * dpr) + 1)
        if x0 < x1 and y0 < y1:
            changed[y0:y1, x0:x1] = False


def diff_regions(base: np.ndarray, cur: np.ndarray, *, dpr: float, pixel_threshold: int,
                 min_area_css: float, masks: list[BBox] | None = None) -> list[Region]:
    """같은 폭의 RGB 배열 두 개 → 바뀐 영역 목록(CSS px). 높이가 다르면 겹치는 부분만."""
    h = min(base.shape[0], cur.shape[0])
    a, b = base[:h].astype(np.int16), cur[:h].astype(np.int16)
    changed = np.abs(a - b).max(axis=2) > pixel_threshold
    _mask_out(changed, masks or [], dpr)
    if not changed.any():
        return []
    H, W = changed.shape
    gh, gw = -(-H // BLOCK), -(-W // BLOCK)
    padded = np.zeros((gh * BLOCK, gw * BLOCK), dtype=bool)
    padded[:H, :W] = changed
    counts = padded.reshape(gh, BLOCK, gw, BLOCK).sum(axis=(1, 3))
    grid = counts >= MIN_PIXELS_IN_BLOCK

    seen = np.zeros_like(grid)
    regions = []
    for gy, gx in zip(*np.nonzero(grid)):
        if seen[gy, gx]:
            continue
        stack, cells = [(gy, gx)], []
        seen[gy, gx] = True
        while stack:  # 8방향 + 한 칸 틈까지 같은 영역(글자 사이 빈칸으로 쪼개지지 않게)
            cy, cx = stack.pop()
            cells.append((cy, cx))
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < gh and 0 <= nx < gw and grid[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
        ys, xs = [c[0] for c in cells], [c[1] for c in cells]
        y0, y1 = min(ys) * BLOCK, min(H, (max(ys) + 1) * BLOCK)
        x0, x1 = min(xs) * BLOCK, min(W, (max(xs) + 1) * BLOCK)
        sub = changed[y0:y1, x0:x1]
        ry, rx = np.nonzero(sub)  # 칸 경계가 아니라 실제 바뀐 픽셀 경계로 줄임
        y0, y1, x0, x1 = y0 + ry.min(), y0 + ry.max() + 1, x0 + rx.min(), x0 + rx.max() + 1
        reg = Region(x0 / dpr, y0 / dpr, (x1 - x0) / dpr, (y1 - y0) / dpr, int(sub.sum()))
        if reg.width * reg.height >= min_area_css:
            regions.append(reg)
    regions.sort(key=lambda r: -r.pixels)
    return regions


def _nearest_element(cap: Capture, r: Region):
    """바뀐 영역과 가장 많이 겹치는 보이는 요소(가장 작은 것 우선) — 메시지와 묶음 기준."""
    best, best_key = None, None
    for el in cap.elements:
        if not el.visible or el.bbox.width <= 1 or el.bbox.height <= 1:
            continue
        b = el.bbox
        ix = max(0, min(b.x + b.width, r.x + r.width) - max(b.x, r.x))
        iy = max(0, min(b.y + b.height, r.y + r.height) - max(b.y, r.y))
        inter = ix * iy
        if inter <= 0:
            continue
        cover = inter / (r.width * r.height)  # 영역이 요소 안에 얼마나 들어가는지
        key = (round(cover, 1), -(b.width * b.height))
        if best_key is None or key > best_key:
            best, best_key = el, key
    return best


def check_visual(cap: Capture, config: ProjectConfig, rel: str, run_dir: Path) -> list[CheckResult]:
    base_dir = config.sources.baseline_dir
    if not base_dir:
        return [make("VISUAL-DIFF", RULE, cap, rel, "NOT_APPLICABLE", "기준 화면 폴더(sources.baseline_dir)가 설정에 없음")]
    png, meta_p = baseline_paths(base_dir, cap.screen_id, cap.browser, cap.viewport.name)
    if not png.exists() or not meta_p.exists():
        return [make("VISUAL-DIFF", RULE, cap, rel, "NOT_APPLICABLE",
                     "이 화면·브라우저·크기의 승인된 기준 화면이 없음 — approve로 먼저 승인")]
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    if meta.get("platform") != cap.platform:
        return [make("VISUAL-DIFF", RULE, cap, rel, "NOT_APPLICABLE",
                     f"기준 화면 OS({meta.get('platform')})와 이번 OS({cap.platform})가 달라 글꼴 렌더링 차이로 비교 불가")]
    if not cap.screenshot or not (run_dir / cap.screenshot).exists():
        return [make("VISUAL-DIFF", RULE, cap, rel, "NOT_APPLICABLE", "이번 스크린샷 파일 없음")]
    with Image.open(png) as im:
        base = np.asarray(im.convert("RGB"))
    with Image.open(run_dir / cap.screenshot) as im:
        cur = np.asarray(im.convert("RGB"))
    if base.shape[1] != cur.shape[1]:
        return [make("VISUAL-DIFF", RULE, cap, rel, "NOT_APPLICABLE",
                     f"기준 화면과 이미지 폭이 다름({base.shape[1]} → {cur.shape[1]}px) — viewport·배율 설정이 바뀜")]

    dpr = cap.document.device_pixel_ratio if cap.document else cap.viewport.device_scale_factor
    masks = list(cap.masked_regions) + [BBox(**m) for m in meta.get("masked_regions", [])]
    tol = config.tolerances
    regions = diff_regions(base, cur, dpr=dpr, pixel_threshold=tol.visual_pixel_threshold,
                           min_area_css=tol.visual_min_area_px, masks=masks)
    ev = [Evidence(type="BASELINE", ref=str(png), quote=f"기준 승인 {meta.get('approved_at')} · run {meta.get('run_id')}")]
    out = []
    bh, ch = base.shape[0] / dpr, cur.shape[0] / dpr
    if abs(bh - ch) >= 1:
        out.append(make("VISUAL-DIFF", RULE, cap, rel, "REVIEW_REQUIRED",
                        f"페이지 높이가 바뀜 {bh:.0f} → {ch:.0f}px — 겹치는 높이까지만 비교",
                        expected=f"{bh:.0f}px", actual=f"{ch:.0f}px", evidence=ev, target="page-height",
                        group_by_expected=False))
    if not regions:
        out.append(make("VISUAL-DIFF", RULE, cap, rel, "PASS", "기준 화면과 같음(잡음 허용 범위 안)",
                        evidence=ev, target="page"))
        return out
    for i, r in enumerate(regions[:MAX_REGIONS]):
        el = _nearest_element(cap, r)
        where = f"'{(el.text or el.name or el.selector)[:30]}' 근처" if el else "요소 없는 곳"
        target = f"near:{el.selector}" if el else f"region:{round(r.x / 40)}:{round(r.y / 40)}"
        res = make("VISUAL-DIFF", RULE, cap, rel, "REVIEW_REQUIRED",
                   f"기준 화면과 다른 영역 — {where} (x {r.x:.0f}, y {r.y:.0f}, {r.width:.0f}×{r.height:.0f}px, "
                   f"바뀐 픽셀 {r.pixels})", evidence=ev, target=target, group_by_expected=False)
        out.append(res.model_copy(update={"bbox": BBox(x=r.x, y=r.y, width=r.width, height=r.height),
                                          "selector": el.selector if el else None}))
    if len(regions) > MAX_REGIONS:
        out.append(make("VISUAL-DIFF", RULE, cap, rel, "REVIEW_REQUIRED",
                        f"바뀐 영역이 {len(regions)}곳 — 큰 것 {MAX_REGIONS}곳만 따로 표시, 나머지는 전체 스크린샷 확인",
                        evidence=ev, target="many-regions"))
    return out


class ApproveError(Exception):
    pass


def approve(config: ProjectConfig, run_dir: Path, screens: list[str] | None = None,
            overwrite: bool = False) -> list[Path]:
    """수집 결과의 스크린샷을 기준 화면으로 복사. 사람이 리포트를 보고 직접 실행하는 명령."""
    from autouiqa.report.evidence import sha256_of
    base_dir = config.sources.baseline_dir
    if not base_dir:
        raise ApproveError("설정에 sources.baseline_dir가 없습니다")
    manifest = RunManifest.model_validate_json((run_dir / "run.json").read_text(encoding="utf-8"))
    todo = []
    for rel in manifest.captures:
        cap = Capture.model_validate_json((run_dir / rel).read_text(encoding="utf-8"))
        if screens and cap.screen_id not in screens:
            continue
        if cap.status != "OK" or not cap.screenshot:
            continue
        shot = run_dir / cap.screenshot
        if not shot.exists() or sha256_of(shot) != cap.screenshot_sha256:
            raise ApproveError(f"원본 스크린샷이 없거나 수집 때와 해시가 다름: {cap.screenshot}")
        png, meta = baseline_paths(base_dir, cap.screen_id, cap.browser, cap.viewport.name)
        if png.exists() and not overwrite:
            raise ApproveError(f"이미 기준 화면이 있습니다: {png} (--overwrite로 교체, 기존 것은 _history로 이동)")
        todo.append((cap, shot, png, meta))
    if not todo:
        raise ApproveError("승인할 수집 결과가 없습니다(상태 OK인 화면 없음 또는 --screen 불일치)")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    written = []
    for cap, shot, png, meta in todo:
        png.parent.mkdir(parents=True, exist_ok=True)
        if png.exists():
            hist = base_dir / "_history" / stamp / cap.screen_id
            hist.mkdir(parents=True, exist_ok=True)
            for p in (png, meta):
                if p.exists():
                    shutil.move(str(p), str(hist / p.name))
        shutil.copyfile(shot, png)
        # 요소 데이터도 함께 — 디자인 비교에서 '승인 때부터 있던 차이'를 가려내는 데 씀
        cap_json = png.with_suffix(".capture.json")
        if cap_json.exists():
            hist = base_dir / "_history" / stamp / cap.screen_id
            hist.mkdir(parents=True, exist_ok=True)
            shutil.move(str(cap_json), str(hist / cap_json.name))
        cap_json.write_text(cap.model_dump_json(), encoding="utf-8")
        meta.write_text(json.dumps({
            "screen_id": cap.screen_id, "browser": cap.browser, "browser_version": cap.browser_version,
            "viewport": cap.viewport.name, "platform": cap.platform, "run_id": manifest.run_id,
            "source": cap.screenshot, "sha256": cap.screenshot_sha256,
            "approved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "masked_regions": [r.model_dump() for r in cap.masked_regions],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        written.append(png)
    return written
