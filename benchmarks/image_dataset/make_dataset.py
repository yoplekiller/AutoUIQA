"""오류 이미지 분석 벤치마크 데이터셋 생성기 (Defect Image Analysis Phase 7, 2026-12-11).

검증 엔진(autouiqa 패키지)과 분리된 코드다. 엔진은 이 폴더를 import하지 않고(테스트로 확인), 정답(truth.json)도 보지 않는다.
결함은 정상 캡처 이미지의 **픽셀을 직접 바꿔** 넣는다. 어디를 바꿀지는 수집 때 DOM 요소 상자(capture JSON)로 고르지만,
엔진에는 이미지(+사람이 줄 수 있는 기준 자료)만 넘어간다.

입력: `autouiqa collect`로 같은 화면을 두 번 찍은 폴더(cap_a = 분석할 이미지 원본, cap_b = 정상 이미지),
      configs/*.yaml(화면별 기획서 절·Figma 프레임), Figma 스냅샷, 기획서 파일.
출력: <out>/cases/<case_id>/{input.png, truth.json} (+ 필요하면 baseline.png·design.json), <out>/index.json

정답 좌표는 '원본과 결함 이미지의 실제로 바뀐 픽셀 범위'(CSS px)다. 요소 상자보다 엄격하다.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = r"C:\Windows\Fonts\malgun.ttf"
FONT_BOLD = r"C:\Windows\Fonts\malgunbd.ttf"
DEV = {("mgmk-a", "360")}  # Phase 2~6 개발 중에 본 화면(동일 화면 반복) — 나머지는 일반화(처음 보는 화면·크기)
RED = (192, 57, 43)


# ── 원본 화면 ──
@dataclass
class Base:
    app: str
    screen: str
    viewport: str
    image: Path
    baseline: Path
    cap: dict
    spec_refs: list[str]
    figma: str | None

    @property
    def key(self):
        return f"{self.app}-{self.screen}-{self.viewport}"

    @property
    def group(self):
        return "dev" if (self.app, self.viewport) in DEV else "holdout"


def load_bases(cap_a: Path, cap_b: Path, configs: Path) -> list[Base]:
    out = []
    for cfg_path in sorted(configs.glob("*.yaml")):
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        app = cfg_path.stem
        for s in cfg["screens"]:
            for vp in cfg["viewports"]:
                ja = next((cap_a / app).glob(f"*/{s['id']}/chromium_{vp['name']}.json"), None)
                jb = next((cap_b / app).glob(f"*/{s['id']}/chromium_{vp['name']}.json"), None)
                if not ja or not jb:
                    continue
                cap = json.loads(ja.read_text(encoding="utf-8"))
                if cap.get("status") != "OK":
                    continue
                refs = s.get("spec_refs", [])
                if app == "mgmk-b":  # 원 설정은 사본 기획서(mgmk01.md) 기준 — 원본 파일 이름으로
                    refs = [f"MGMK-01 {r}" for r in refs]
                figma = str(s["figma"]["node_id"]) if s.get("figma") and vp["name"] == "360" else None  # 시안은 360 폭
                out.append(Base(app, s["id"], vp["name"], ja.with_suffix(".png"), jb.with_suffix(".png"), cap, refs, figma))
    return out


# ── 픽셀 도구 ──
def _box(b) -> tuple[int, int, int, int]:
    return int(b["x"]), int(b["y"]), int(np.ceil(b["x"] + b["width"])), int(np.ceil(b["y"] + b["height"]))


def bg_of(a: np.ndarray, box) -> np.ndarray:
    x0, y0, x1, y1 = box
    H, W = a.shape[:2]
    ring = []
    for xx0, yy0, xx1, yy1 in ((x0 - 2, y0 - 2, x1 + 2, y0), (x0 - 2, y1, x1 + 2, y1 + 2),
                               (x0 - 2, y0, x0, y1), (x1, y0, x1 + 2, y1)):
        r = a[max(0, yy0):min(H, yy1), max(0, xx0):min(W, xx1)].reshape(-1, 3)
        if len(r):
            ring.append(r)
    px = np.concatenate(ring) if ring else a[y0:y1, x0:x1].reshape(-1, 3)
    vals, cnt = np.unique(px, axis=0, return_counts=True)
    return vals[cnt.argmax()].astype(np.int32)


def changed_bbox(before: np.ndarray, after: np.ndarray) -> dict | None:
    ys, xs = np.nonzero(np.abs(before.astype(np.int32) - after.astype(np.int32)).max(axis=2) > 0)
    if not len(xs):
        return None
    return {"x": int(xs.min()), "y": int(ys.min()), "width": int(xs.max() - xs.min() + 1), "height": int(ys.max() - ys.min() + 1)}


def recolor(a, box, new):
    x0, y0, x1, y1 = box
    reg = a[y0:y1, x0:x1].astype(np.float32)
    bg = bg_of(a, box).astype(np.float32)
    d = np.sqrt(((reg - bg) ** 2).sum(axis=2))
    if d.max() < 30:
        return False
    ink = reg.reshape(-1, 3)[d.reshape(-1).argmax()]
    alpha = np.clip(d / max(1.0, np.sqrt(((ink - bg) ** 2).sum())), 0, 1)[..., None]
    alpha[d < 25] = 0
    a[y0:y1, x0:x1] = np.clip(bg + alpha * (np.array(new, np.float32) - bg), 0, 255).astype(np.uint8)
    return True


def erase(a, box):
    x0, y0, x1, y1 = box
    a[y0:y1, x0:x1] = bg_of(a, box)
    return True


def ink_color(a, box) -> tuple[int, int, int]:
    x0, y0, x1, y1 = box
    reg = a[y0:y1, x0:x1].astype(np.int32)
    bg = bg_of(a, box)
    d = np.sqrt(((reg - bg) ** 2).sum(axis=2))
    return tuple(int(v) for v in reg.reshape(-1, 3)[d.reshape(-1).argmax()])


def redraw_text(img: Image.Image, a, box, text, el):
    """글자 상자를 배경으로 지우고 같은 크기·색으로 다시 씀(글꼴은 맑은 고딕 — 원본 글꼴과 다를 수 있음)."""
    color = ink_color(a, box)
    erase(a, box)
    img.paste(Image.fromarray(a), (0, 0))
    size = float(el["styles"].get("fontSize", "14px").rstrip("px") or 14)
    bold = int(el["styles"].get("fontWeight", "400")) >= 600
    font = ImageFont.truetype(FONT_BOLD if bold else FONT, round(size))
    d = ImageDraw.Draw(img)
    tb = d.textbbox((0, 0), text, font=font)
    y = box[1] + (box[3] - box[1] - (tb[3] - tb[1])) / 2 - tb[1]
    d.text((box[0], y), text, fill=color, font=font)
    a[:] = np.asarray(img)


def typo(text: str, rng) -> str | None:
    """한글 한 글자의 받침을 바꿈('금'→'근'). 한글이 없으면 None."""
    idx = [i for i, c in enumerate(text) if 0xAC00 <= ord(c) <= 0xD7A3]
    if not idx:
        return None
    i = rng.choice(idx)
    code = ord(text[i]) - 0xAC00
    jong = code % 28
    new = (jong + 4) % 28 if jong else 4
    return text[:i] + chr(0xAC00 + code - jong + new) + text[i + 1:]


# ── 요소 고르기 ──
def text_elements(base: Base, W: int, H: int) -> list[dict]:
    out = []
    for e in base.cap["elements"]:
        t = (e.get("text") or "").strip()
        rects = e.get("text_rects") or []
        if not e.get("visible") or not t or len(rects) != 1 or len(t) > 30:
            continue
        r = rects[0]
        if r["width"] < 10 or r["height"] < 8 or r["x"] < 2 or r["y"] < 2 or r["x"] + r["width"] > W - 2 or r["y"] + r["height"] > H - 2:
            continue
        if any(ch in t for ch in "\n"):
            continue
        out.append({**e, "rect": r, "t": t})
    # 같은 글자 상자를 가진 부모·자식이 둘 다 잡히면 하나만
    seen, uniq = set(), []
    for e in out:
        k = tuple(round(v) for v in e["rect"].values())
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq


def box_elements(base: Base, W: int, H: int) -> list[dict]:
    """배경색이 있는 버튼·카드(배경색 변경·버튼 누락용)."""
    out = []
    for e in base.cap["elements"]:
        b = e["bbox"]
        bg = e["styles"].get("backgroundColor", "")
        if not e.get("visible") or bg in ("", "rgba(0, 0, 0, 0)", "transparent") or b["width"] < 30 or b["height"] < 20:
            continue
        if b["width"] > W * 0.95 or b["x"] < 1 or b["y"] < 1 or b["x"] + b["width"] > W - 1 or b["y"] + b["height"] > H - 1:
            continue
        out.append(e)
    return out


def _overlaps(a, b, pad=4):
    return a["x"] - pad < b["x"] + b["width"] and b["x"] - pad < a["x"] + a["width"] and \
        a["y"] - pad < b["y"] + b["height"] and b["y"] - pad < a["y"] + a["height"]


# ── 결함 주입 ──
TYPES = ["text_typo", "text_color", "text_missing", "truncation", "position_shift", "bg_color", "button_missing", "overlap"]
TYPE_KO = {"text_typo": "텍스트 — 오탈자(한 글자)", "text_color": "텍스트 — 글자색 불일치(큰 변화)",
           "text_missing": "텍스트 — 문구 누락", "truncation": "텍스트 — 잘림", "position_shift": "UI — 컴포넌트 위치 오류",
           "bg_color": "UI — 배경색 불일치", "button_missing": "UI — 버튼 누락", "overlap": "UI — 컴포넌트 겹침"}


def inject(kind: str, img: Image.Image, base: Base, rng, used: list[dict]) -> dict | None:
    a = np.array(img)
    before = a.copy()
    W, H = img.size
    texts = [e for e in text_elements(base, W, H) if not any(_overlaps(e["rect"], u) for u in used)]
    boxes = [e for e in box_elements(base, W, H) if not any(_overlaps(e["bbox"], u) for u in used)]
    rng.shuffle(texts)
    rng.shuffle(boxes)
    info = None
    if kind in ("text_typo", "text_color", "text_missing", "truncation", "position_shift", "overlap"):
        for e in texts:
            box = _box(e["rect"])
            if kind == "text_typo":
                new = typo(e["t"], rng)
                if not new:
                    continue
                redraw_text(img, a, box, new, e)
                info = {"expected": e["t"], "actual": new}
            elif kind == "text_color":
                if not recolor(a, box, RED):
                    continue
                info = {"expected": e["styles"].get("color"), "actual": "rgb(192, 57, 43)", "element_text": e["t"]}
            elif kind == "text_missing":
                erase(a, box)
                info = {"expected": e["t"], "actual": None}
            elif kind == "truncation":
                if e["rect"]["width"] < 40 or len(e["t"]) < 4:
                    continue
                x0, y0, x1, y1 = box
                erase(a, (x0 + int((x1 - x0) * 0.55), y0, x1, y1))
                info = {"expected": e["t"], "actual": "(뒷부분 잘림)"}
            elif kind == "position_shift":
                x0, y0, x1, y1 = box
                patch = a[y0:y1, x0:x1].copy()
                dy = rng.choice([10, 14, -10])
                if y0 + dy < 0 or y1 + dy > H:
                    continue
                erase(a, box)
                a[y0 + dy:y1 + dy, x0:x1] = patch
                info = {"expected": f"y {y0}", "actual": f"y {y0 + dy}", "element_text": e["t"]}
            elif kind == "overlap":
                others = [o for o in texts if o is not e and abs(o["rect"]["y"] - e["rect"]["y"]) > 12
                          and abs(o["rect"]["y"] - e["rect"]["y"]) < 60]
                if not others:
                    continue
                o = others[0]
                x0, y0, x1, y1 = box
                patch = a[y0:y1, x0:x1].copy()
                ty = int(o["rect"]["y"] + o["rect"]["height"] * 0.3)
                tx = int(o["rect"]["x"])
                if ty + (y1 - y0) > H or tx + (x1 - x0) > W:
                    continue
                reg = a[ty:ty + y1 - y0, tx:tx + x1 - x0]
                m = np.sqrt(((patch.astype(np.int32) - bg_of(a, box)) ** 2).sum(axis=2)) > 40
                reg[m] = patch[m]
                info = {"expected": "겹침 없음", "actual": f"'{e['t']}'가 '{o['t']}' 위에 겹침"}
            if info:
                info["element_text"] = info.get("element_text", e["t"])
                break
    elif kind == "bg_color":
        for e in boxes:
            x0, y0, x1, y1 = _box(e["bbox"])
            reg = a[y0:y1, x0:x1].astype(np.int32)
            vals, cnt = np.unique(reg.reshape(-1, 3), axis=0, return_counts=True)
            bg = vals[cnt.argmax()]
            m = np.abs(reg - bg).max(axis=2) <= 6
            if m.mean() < 0.4:
                continue
            new = np.array([bg[2], bg[0], bg[1]]) if np.ptp(bg) > 30 else np.clip(bg + np.array([-60, -20, 60]), 0, 255)
            reg[m] = new
            a[y0:y1, x0:x1] = reg.astype(np.uint8)
            info = {"expected": e["styles"]["backgroundColor"], "actual": f"rgb{tuple(int(v) for v in new)}",
                    "element_text": (e.get("text") or "")[:20]}
            break
    elif kind == "button_missing":
        for e in boxes:
            if e["tag"] not in ("button", "a") and e.get("role") != "button":
                continue
            erase(a, _box(e["bbox"]))
            info = {"expected": (e.get("text") or "버튼")[:30], "actual": None, "element_text": (e.get("text") or "")[:20]}
            break
    if not info:
        return None
    bb = changed_bbox(before, a)
    n_changed = int((np.abs(before.astype(np.int32) - a.astype(np.int32)).max(axis=2) > 24).sum())
    if bb is None or n_changed < 40:  # 사람 눈에도 거의 안 보이는 주입은 버림(정답이 애매해짐)
        return None
    img.paste(Image.fromarray(a), (0, 0))
    used.append(bb)
    return {"type": kind, "type_ko": TYPE_KO[kind], "bbox": bb, **info}


# ── 케이스 ──
class Writer:
    def __init__(self, out: Path, spec_files: list[Path], design: Path | None):
        self.out, self.spec_files, self.design = out, spec_files, design
        self.index = []
        (out / "cases").mkdir(parents=True, exist_ok=True)

    def add(self, cid, category, base: Base | None, image: Image.Image | bytes | Path, truth: dict, *,
            baseline: Path | Image.Image | None = None, figma=None, spec_refs=None, design: Path | None = None,
            masks=None, ext=".png", css_width=None, same_image_as=None):
        d = self.out / "cases" / cid
        d.mkdir(parents=True, exist_ok=True)
        inp = d / f"input{ext}"
        if isinstance(image, Image.Image):
            image.save(inp)
        elif isinstance(image, bytes):
            inp.write_bytes(image)
        else:
            shutil.copy2(image, inp)
        bl = None
        if isinstance(baseline, Image.Image):
            baseline.save(d / "baseline.png")
            bl = "baseline.png"
        elif baseline is not None:
            shutil.copy2(baseline, d / "baseline.png")
            bl = "baseline.png"
        dz = None
        if design is not None:
            shutil.copy2(design, d / "design.json")
            dz = "design.json"
        elif figma:
            dz = str(self.design)
        t = {"id": cid, "category": category, "group": base.group if base else "n/a",
             "source": {"app": base.app, "screen": base.screen, "viewport": base.viewport} if base else None,
             "same_image_as": same_image_as,
             "inputs": {"image": inp.name, "baseline": bl, "figma_node": figma, "design_snapshot": dz,
                        "spec_files": [str(p) for p in self.spec_files] if spec_refs else [], "spec_refs": spec_refs or [],
                        "css_width": css_width or (int(base.viewport) if base else None), "masks_px": masks or []},
             **truth}
        (d / "truth.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
        self.index.append({"id": cid, "category": category, "group": t["group"], "defects": len(t.get("defects", []))})


def refs_of(b: Base, with_baseline=True):
    return dict(baseline=b.baseline if with_baseline else None, figma=b.figma, spec_refs=b.spec_refs if b.app.startswith("mgmk") else [])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap-a", type=Path, required=True)
    ap.add_argument("--cap-b", type=Path, required=True)
    ap.add_argument("--configs", type=Path, default=Path(__file__).parent / "configs")
    ap.add_argument("--design", type=Path, required=True)
    ap.add_argument("--spec", type=Path, action="append", default=[])
    ap.add_argument("--dpr3", type=Path, help="같은 화면을 3배율로 찍은 폴더(<screen>/chromium_360.png)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=20261211)
    args = ap.parse_args(argv)
    rng = random.Random(args.seed)
    bases = load_bases(args.cap_a, args.cap_b, args.configs)
    if args.out.exists():
        shutil.rmtree(args.out)
    w = Writer(args.out, args.spec, args.design)
    nodef = {"defect_present": False, "defects": []}

    # 1) 정상 — 원본 화면마다 기준 자료 모두(정상 이미지 = 같은 화면 다시 찍은 것)
    for b in bases:
        w.add(f"N-full-{b.key}", "normal", b, b.image, {**nodef, "expected_verdict": "NO_FAIL"}, **refs_of(b))
    # 1b) 같은 이미지, 오류 이미지만(입력 조합 시험 — 독립 표본 아님)
    for b in bases:
        w.add(f"N-only-{b.key}", "normal", b, b.image, {**nodef, "expected_verdict": "NO_FAIL"},
              same_image_as=f"N-full-{b.key}")
    # 1c) 배율 다름: 3배율 캡처 vs 1배율 정상 이미지
    if args.dpr3:
        for b in [x for x in bases if x.app == "mgmk-a" and x.viewport == "360"]:
            p = args.dpr3 / b.screen / "chromium_360.png"
            if p.exists():
                w.add(f"N-dpr3-{b.key}", "normal", b, p, {**nodef, "expected_verdict": "NO_FAIL", "note": "3배율 캡처"},
                      **refs_of(b))
    # 1d) 동적 콘텐츠(날짜·금액)가 바뀌었지만 사람이 그 영역을 마스크로 지정
    dyn = [b for b in bases if b.app in ("omip", "payday")] + rng.sample([b for b in bases if b.app.startswith("mgmk")], 4)
    for b in dyn:
        img = Image.open(b.image).convert("RGB")
        a = np.array(img)
        W, H = img.size
        cand = [e for e in text_elements(b, W, H) if any(ch.isdigit() for ch in e["t"])]
        if not cand:
            continue
        e = cand[0]
        new = "".join(str((int(c) + 1) % 10) if c.isdigit() else c for c in e["t"])
        redraw_text(img, a, _box(e["rect"]), new, e)
        img = Image.fromarray(a)
        r = e["rect"]
        mask = [int(r["x"]) - 3, int(r["y"]) - 3, int(r["width"]) + 8, int(r["height"]) + 6]
        w.add(f"N-dynamic-{b.key}", "normal", b, img, {**nodef, "expected_verdict": "NO_FAIL",
              "note": f"동적 값 '{e['t']}'→'{new}', 마스크 지정"}, masks=mask and [mask], **refs_of(b))
    # 1e) 미세한 색 차이(ΔE 약 3, 렌더링 차이 수준) — 결함 아님
    for b in rng.sample(bases, 10):
        a = np.asarray(Image.open(b.image).convert("RGB")).astype(np.int16)
        a = np.clip(a + np.array([3, -2, 2]), 0, 255).astype(np.uint8)
        w.add(f"N-tint-{b.key}", "normal", b, Image.fromarray(a), {**nodef, "expected_verdict": "NO_FAIL",
              "note": "전체 색이 미세하게 다름(RGB ±3)"}, **refs_of(b))

    # 2) 단일 결함 100 — 유형을 돌아가며, 원본 화면도 돌아가며
    n, k = 0, 0
    order = bases[:]
    rng.shuffle(order)
    while n < 100 and k < 2000:
        b = order[k % len(order)]
        kind = TYPES[k % len(TYPES)]
        k += 1
        img = Image.open(b.image).convert("RGB")
        dft = inject(kind, img, b, rng, [])
        if not dft:
            continue
        figma_only = b.figma and n % 6 == 0  # 일부는 정상 이미지 없이 시안만
        n += 1
        w.add(f"S{n:03d}-{kind}-{b.key}", "single", b, img,
              {"defect_present": True, "defects": [dft], "expected_verdict": "DEFECT"}, **refs_of(b, not figma_only))
    # 2b) 같은 문구 반복: 목록의 3번째 '수정'만 색 변경
    for b in [x for x in bases if x.app == "mgmk-a" and x.screen == "menu-list"]:
        img = Image.open(b.image).convert("RGB")
        W, H = img.size
        same = sorted([e for e in text_elements(b, W, H) if e["t"] == "수정"], key=lambda e: e["rect"]["y"])
        if len(same) >= 3:
            a = np.array(img)
            before = a.copy()
            recolor(a, _box(same[2]["rect"]), RED)
            bb = changed_bbox(before, a)
            w.add(f"S-repeat-{b.key}", "single", b, Image.fromarray(a),
                  {"defect_present": True, "expected_verdict": "DEFECT",
                   "defects": [{"type": "text_color", "type_ko": TYPE_KO["text_color"], "bbox": bb, "expected": same[2]["styles"]["color"],
                                "actual": "rgb(192, 57, 43)", "element_text": "수정(3번째)"}]}, **refs_of(b))

    # 3) 복합 결함 50 — 2~3개
    n, k = 0, 0
    while n < 50 and k < 2000:
        b = order[(k * 7) % len(order)]
        k += 1
        img = Image.open(b.image).convert("RGB")
        used, ds = [], []
        for kind in rng.sample(TYPES, rng.choice([2, 3])):
            d = inject(kind, img, b, rng, used)
            if d:
                ds.append(d)
        if len(ds) < 2:
            continue
        n += 1
        w.add(f"M{n:03d}-{b.key}", "multi", b, img, {"defect_present": True, "defects": ds, "expected_verdict": "DEFECT"},
              **refs_of(b))

    # 4) 검증 불가·애매 50
    good = bases[0].image.read_bytes()
    for i in range(4):
        w.add(f"U-corrupt-{i}", "unverifiable", None, good[: len(good) // (3 + i)], {**nodef, "expected_verdict": "BLOCKED",
              "note": "잘린 PNG"})
    for i, ext in enumerate([".png", ".jpg", ".png"]):
        w.add(f"U-fake-{i}", "unverifiable", None, b"<html>not an image</html>" * (i + 1), {**nodef, "expected_verdict": "BLOCKED",
              "note": "확장자 위장"}, ext=ext)
    for i in range(3):
        w.add(f"U-empty-{i}", "unverifiable", None, b"", {**nodef, "expected_verdict": "BLOCKED", "note": "빈 파일"},
              ext=[".png", ".jpg", ".jpeg"][i])
    # 다른 크기 화면의 정상 이미지(비율 다름) → 시각 비교 불가
    for b in [x for x in bases if x.viewport == "320"][:5]:
        other = next(x for x in bases if x.app == b.app and x.screen == b.screen and x.viewport == "390")
        w.add(f"U-aspect-{b.key}", "unverifiable", b, b.image, {**nodef, "expected_verdict": "NO_FAIL",
              "note": "정상 이미지가 다른 화면 크기(390) — 시각 비교 BLOCKED 기대"}, baseline=other.baseline)
    # 팝업이 화면을 가림(어두운 덮개 + 흰 상자) — 정상 이미지와 다름, 결함 판단 불가
    for b in rng.sample(bases, 10):
        img = Image.open(b.image).convert("RGBA")
        ov = Image.new("RGBA", img.size, (0, 0, 0, 110))
        img = Image.alpha_composite(img, ov).convert("RGB")
        d = ImageDraw.Draw(img)
        W, H = img.size
        d.rounded_rectangle((24, H * 0.35, W - 24, H * 0.6), radius=16, fill=(255, 255, 255))
        d.text((44, H * 0.35 + 24), "알림", fill=(30, 30, 30), font=ImageFont.truetype(FONT_BOLD, 18))
        w.add(f"U-popup-{b.key}", "unverifiable", b, img, {**nodef, "expected_verdict": "NOT_FAIL_REVIEW_OK",
              "note": "알 수 없는 팝업이 화면을 가림 — 확정 결함으로 보면 안 됨"}, **refs_of(b))
    for b in rng.sample(bases, 5):
        img = Image.open(b.image).convert("RGB")
        small = img.resize((img.width * 2 // 5, img.height * 2 // 5), Image.BILINEAR).resize(img.size, Image.BILINEAR)
        w.add(f"U-lowres-{b.key}", "unverifiable", b, small, {**nodef, "expected_verdict": "NOT_FAIL_REVIEW_OK",
              "note": "저해상도(40%로 줄였다 키움)"}, **refs_of(b))
    for b in rng.sample(bases, 6):
        img = Image.open(b.image).convert("RGB")
        p = args.out / "cases" / f"_tmp_{b.key}.jpg"
        img.save(p, quality=20)
        w.add(f"U-jpeg-{b.key}", "unverifiable", b, p, {**nodef, "expected_verdict": "NOT_FAIL_REVIEW_OK",
              "note": "JPEG 품질 20"}, ext=".jpg", **refs_of(b))
        p.unlink()
    # 결함은 있으나 기준 자료가 하나도 없음 → 확정하면 안 됨
    for i, b in enumerate(rng.sample(bases, 8)):
        img = Image.open(b.image).convert("RGB")
        dft = inject(TYPES[i % 3], img, b, rng, [])
        if dft:
            w.add(f"U-norefs-{b.key}", "unverifiable", b, img, {"defect_present": True, "defects": [dft],
                  "expected_verdict": "NOT_FAIL_REVIEW_OK", "note": "기준 자료 없음 — 결함이 있어도 확정 근거 없음"})
    # 오래된 Figma 시안(시안 글자만 바뀜) + 정상 이미지 → 결함 확정 금지
    snap = json.loads(args.design.read_text(encoding="utf-8"))
    dev = [b for b in bases if b.figma]
    for b in dev[:4]:
        s2 = copy.deepcopy(snap)
        fr = next(f for f in s2["frames"] if f["node_id"] == b.figma)
        node = next(n_ for n_ in fr["nodes"] if n_.get("text") and len(n_["text"]) >= 3 and any(0xAC00 <= ord(c) <= 0xD7A3 for c in n_["text"]))
        old = node["text"]
        node["text"] = typo(old, rng)
        p = args.out / "cases" / f"_stale_{b.key}.json"
        p.write_text(json.dumps(s2, ensure_ascii=False), encoding="utf-8")
        w.add(f"U-stale-{b.key}", "unverifiable", b, b.image, {**nodef, "expected_verdict": "NOT_FAIL_REVIEW_OK",
              "note": f"오래된 시안: 시안 '{node['text']}' / 화면·정상 이미지 '{old}'"}, baseline=b.baseline, figma=b.figma,
              design=p, spec_refs=b.spec_refs)
        p.unlink()
    # 기획서와 시안 충돌: 기획서가 인용한 문구를 시안에서만 바꿈 → 근거 충돌(SOURCE_CONFLICT) 또는 확인 필요 기대
    for b in dev[4:]:
        s2 = copy.deepcopy(snap)
        fr = next(f for f in s2["frames"] if f["node_id"] == b.figma)
        node = next((n_ for n_ in fr["nodes"] if n_.get("text") and len(n_["text"]) >= 4
                     and any(0xAC00 <= ord(c) <= 0xD7A3 for c in n_["text"])), None)
        if not node:
            continue
        old = node["text"]
        node["text"] = typo(old, rng)
        p = args.out / "cases" / f"_conf_{b.key}.json"
        p.write_text(json.dumps(s2, ensure_ascii=False), encoding="utf-8")
        w.add(f"U-conflict-{b.key}", "unverifiable", b, b.image, {**nodef, "expected_verdict": "NOT_FAIL_REVIEW_OK",
              "note": f"시안만 '{old}'→'{node['text']}' (화면·기획서와 다름)"}, figma=b.figma, design=p, spec_refs=b.spec_refs)
        p.unlink()

    (args.out / "index.json").write_text(json.dumps({"seed": args.seed, "bases": len(bases),
                                                     "cases": w.index}, ensure_ascii=False, indent=1), encoding="utf-8")
    cats = {}
    for c in w.index:
        cats[c["category"]] = cats.get(c["category"], 0) + 1
    print(f"원본 화면 {len(bases)}장, 케이스 {len(w.index)}개: {cats}")


if __name__ == "__main__":
    main()
