"""디자인(Figma 스냅샷) 비교 (Phase 2, 2026-12-10).

1) 매핑(디자인 레이어 ↔ 화면 요소)
   - high  : 레이어 이름이 "#값" 또는 "testid=값" → data-testid(또는 id)가 같은 요소
   - medium: TEXT 레이어 글자와 정확히 같은 글자를 가진 보이는 요소가 하나뿐
   - medium: 같은 글자가 여럿이어도 시안 레이어 수 = 화면 요소 수면 읽는 순서대로 짝(text+order)
   - low   : 같은 글자가 여럿인데 수가 다름(위치가 가장 가까운 것) 또는 비슷한 글자(유사도 0.8+)
   low 매핑으로는 FAIL을 내지 않는다(REVIEW_REQUIRED) — 설계 "기준 미만 = REVIEW".
2) 비교는 디자인 프레임 폭 = viewport 폭일 때만(390 시안을 1280 화면에 대지 않음). 아니면 NOT_APPLICABLE.
3) 오토 레이아웃 ≠ CSS → 위치 차이는 FAIL로 올리지 않고 REVIEW만.
4) 디자인 문구가 화면과 다른데 화면 문구가 기획서 따옴표 문구와 같으면 SOURCE_CONFLICT(기획서와 디자인이 서로 다름).
"""

import difflib
import math
import re

from autouiqa.checks.rules import make
from autouiqa.checks.spec_text import extract_quotes, norm
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture, CheckResult, Element, Evidence
from autouiqa.sources.design_snapshot import DesignFrame, DesignNode, load_snapshot

RULE_TEXT = "디자인 TEXT 레이어 글자와 매핑된 화면 요소 글자 비교"
RULE_FONT = "글꼴 크기(허용치)·굵기·글꼴 이름 비교"
RULE_COLOR = "글자색·배경색 색차(ΔE76) 비교"
RULE_SIZE = "testid로 매핑된 요소의 너비·높이 비교(글자 레이어 제외)"
RULE_POS = "프레임 기준 위치 비교 — 오토 레이아웃≠CSS라 REVIEW만"
_TESTID_NAME = re.compile(r"^(?:#|testid=)([A-Za-z0-9_.:-]+)$")
_snapshot_cache: dict[str, object] = {}


# ── 색 ──
def parse_css_color(v: str | None) -> tuple[float, float, float, float] | None:
    if not v:
        return None
    m = re.match(r"rgba?\(\s*([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)", v)
    if m:
        a = m.group(4)
        alpha = 1.0 if a is None else (float(a[:-1]) / 100 if a.endswith("%") else float(a))
        return float(m.group(1)), float(m.group(2)), float(m.group(3)), alpha
    m = re.match(r"#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?$", v)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(m.group(2), 16) / 255 if m.group(2) else 1.0
    return None


def _lab(rgb):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb[:3])
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116  # noqa: E731
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(a, b) -> float:
    return math.dist(_lab(a), _lab(b))


def _weight(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return {"normal": 400.0, "bold": 700.0}.get(str(v).lower())


# ── 매핑 ──
class Mapping:
    def __init__(self, node: DesignNode, el: Element | None, confidence: str, method: str):
        self.node, self.el, self.confidence, self.method = node, el, confidence, method
        self.same: list[Element] = []  # 같은 글자 후보(순서 짝짓기용)


def _el_text(el: Element) -> str:
    return norm(el.full_text or el.text or el.name or "")


def _is_input(e: Element) -> bool:
    return e.tag in ("input", "textarea") or e.role in ("textbox", "searchbox", "combobox")


def map_nodes(frame: DesignFrame, cap: Capture) -> list[Mapping]:
    vis = [e for e in cap.elements if e.visible]
    inputs = [e for e in vis if _is_input(e)]
    out = []
    for n in frame.nodes:
        m = _TESTID_NAME.match(n.name.strip())
        if m:
            key = m.group(1)
            el = next((e for e in vis if e.testid == key), None) or next((e for e in vis if e.id == key), None)
            out.append(Mapping(n, el, "high" if el else "none", "testid"))
            continue
        if n.type != "TEXT" or not (n.text or "").strip():
            continue  # 이름 규칙이 없는 도형·그룹은 매핑하지 않음(장식일 수 있음)
        t = norm(n.text)
        # 입력칸 안의 글자(2026-12-11 먹은만큼): 안내 문구(placeholder)는 입력칸에 매핑,
        # 입력값은 수집하지 않으므로(개인정보) 비교 안 함 — 같은 글자의 다른 요소에 잘못 붙지 않게
        ph = next((e for e in inputs if e.form and e.form.placeholder and norm(e.form.placeholder) == t), None)
        if ph:
            out.append(Mapping(n, ph, "medium", "placeholder"))
            continue
        cx, cy = n.x + n.width / 2, n.y + n.height / 2
        box = next((e for e in inputs if e.bbox.x - 24 <= cx <= e.bbox.x + e.bbox.width + 24
                    and e.bbox.y - 16 <= cy <= e.bbox.y + e.bbox.height + 16), None)
        if box:
            out.append(Mapping(n, None, "none", "input-value"))
            continue
        same = [e for e in vis if norm(e.text) == t or (e.full_text and norm(e.full_text) == t)]
        # 글자를 가진 가장 안쪽 요소만(부모 full_text와 자식 text가 같이 잡히는 것 방지)
        same = [e for e in same if norm(e.text) == t] or same
        if len(same) == 1:
            out.append(Mapping(n, same[0], "medium", "text"))
        elif len(same) > 1:
            m = Mapping(n, min(same, key=lambda e: math.dist((e.bbox.x, e.bbox.y), (n.x, n.y))), "low", "text+position")
            m.same = same
            out.append(m)
        else:
            best, ratio = None, 0.0
            for e in vis:
                et = norm(e.text)
                if et:
                    r = difflib.SequenceMatcher(None, t, et).ratio()
                    if r > ratio:
                        best, ratio = e, r
            out.append(Mapping(n, best if ratio >= 0.8 else None, "low" if ratio >= 0.8 else "none", f"similar {ratio:.2f}"))
    _pair_repeated_by_order(out)
    return out


def _reading_order(x: float, y: float) -> tuple:
    return (round(y / 4), x)  # 4px 안의 높이 차이는 같은 줄로 보고 왼쪽부터


def _pair_repeated_by_order(maps: list[Mapping]) -> None:
    """같은 글자가 여러 개(2026-12-11 먹은만큼 목록의 '수정' 4개): 시안 레이어 수와 화면 요소 수가 같으면
    읽는 순서(위→아래, 왼→오)대로 짝짓고 medium으로 올린다. 수가 다르면 어느 것끼리 짝인지 모르므로 low 그대로."""
    groups: dict[str, list[Mapping]] = {}
    for m in maps:
        if m.method == "text+position":
            groups.setdefault(norm(m.node.text), []).append(m)
    for ms in groups.values():
        same = ms[0].same
        if len(ms) != len(same):
            continue
        ms_sorted = sorted(ms, key=lambda m: _reading_order(m.node.x, m.node.y))
        els_sorted = sorted(same, key=lambda e: _reading_order(e.bbox.x, e.bbox.y))
        for m, e in zip(ms_sorted, els_sorted):
            m.el, m.confidence, m.method = e, "medium", "text+order"


# ── 검사 ──
def _ev(frame: DesignFrame, n: DesignNode, quote: str | None = None) -> list[Evidence]:
    ver = f"@{frame.version}" if frame.version else ""
    return [Evidence(type="DESIGN", ref=f"figma {frame.file_key}{ver} #{n.id} {n.path} / {n.name}".strip(),
                     quote=quote)]


def _spec_quotes(config: ProjectConfig, screen) -> set[str]:
    if not screen.spec_refs or not config.sources.spec_files:
        return set()
    quotes, _ = extract_quotes(config.sources.spec_files, screen.spec_refs)
    return {q.text for q in quotes}


def _snapshot(config: ProjectConfig):
    p = config.sources.design_snapshot
    key = str(p)
    if key not in _snapshot_cache:
        _snapshot_cache[key] = load_snapshot(p)
    return _snapshot_cache[key]


def check_design(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    """디자인 비교. 기준 화면(approve)에 수집 데이터가 있으면 그때부터 있던 차이는 '알려진 차이'(확인 필요)로 낮추고,
    새로 생기거나 값이 바뀐 차이만 FAIL로 둔다 — 시안이 실제 앱보다 오래됐을 때 새 결함이 묻히지 않게(2026-12-11)."""
    out = _check_design(cap, config, rel)
    base = _baseline_capture(cap, config)
    if base is None or not any(r.status == "FAIL" for r in out):
        return out
    before = {r.fingerprint: r for r in _check_design(base, config, rel) if r.status == "FAIL"}
    marked = []
    for r in out:
        if r.status == "FAIL":
            b = before.get(r.fingerprint)
            if b is not None and b.actual == r.actual:
                r = r.model_copy(update={"status": "REVIEW_REQUIRED", "severity": "low",
                                         "message": f"[기준 화면 승인 때부터 있던 차이] {r.message} — 시안이 오래됐거나 알려진 차이"})
            elif b is not None:
                r = r.model_copy(update={"message": f"{r.message} — 기준 화면 때 {b.actual}, 이번에 바뀜"})
            else:
                r = r.model_copy(update={"message": f"{r.message} — 기준 화면엔 없던 차이"})
        marked.append(r)
    return marked


def _baseline_capture(cap: Capture, config: ProjectConfig) -> Capture | None:
    bd = config.sources.baseline_dir
    if not bd:
        return None
    p = bd / cap.screen_id / f"{cap.browser}_{cap.viewport.name}.capture.json"
    if not p.exists():
        return None
    try:
        return Capture.model_validate_json(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


def _check_design(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    screen = next((s for s in config.screens if s.id == cap.screen_id), None)
    ids = ("DESIGN-TEXT",)
    if not screen or not screen.figma or not config.sources.design_snapshot:
        return [make(i, RULE_TEXT, cap, rel, "NOT_APPLICABLE", "이 화면에 연결된 디자인 없음") for i in ids]
    if not config.sources.design_snapshot.exists():
        return [make("DESIGN-TEXT", RULE_TEXT, cap, rel, "NOT_APPLICABLE",
                     f"디자인 스냅샷 파일 없음: {config.sources.design_snapshot.name}")]
    frame = _snapshot(config).frame(screen.figma.node_id)
    if frame is None:
        return [make("DESIGN-TEXT", RULE_TEXT, cap, rel, "NOT_APPLICABLE",
                     f"스냅샷에 프레임 {screen.figma.node_id}가 없음")]
    if abs(frame.width - cap.viewport.width) > 1:
        return [make("DESIGN-TEXT", RULE_TEXT, cap, rel, "NOT_APPLICABLE",
                     f"디자인 폭 {frame.width:.0f}px ≠ 화면 {cap.viewport.width}px — 비교 안 함", target="frame")]

    tol = config.tolerances
    spec = _spec_quotes(config, screen)
    out: list[CheckResult] = []
    found: set[str] = set()

    def add(check_id, rule, status, msg, n, el=None, **kw):
        found.add(check_id)
        out.append(make(check_id, rule, cap, rel, status, msg, el=el, evidence=_ev(frame, n, n.text),
                        target=kw.pop("target", f"design:{n.id}"), **kw))

    page_text = {norm(e.text) for e in cap.elements if e.visible and e.text}
    for mp in map_nodes(frame, cap):
        n, el, conf = mp.node, mp.el, mp.confidence
        label = f"'{n.name}'"
        if el is None:
            if mp.method == "input-value":
                continue  # 입력값은 수집하지 않음 — 비교 불가
            if n.type == "TEXT" and n.text:
                add("DESIGN-TEXT", RULE_TEXT, "REVIEW_REQUIRED",
                    f"디자인 문구 '{norm(n.text)[:40]}'가 화면에 없음 — 다른 상태 화면이거나 빠짐",
                    n, expected=norm(n.text), confidence="low")
            elif mp.method == "testid":
                add("DESIGN-TEXT", RULE_TEXT, "REVIEW_REQUIRED",
                    f"디자인 레이어 {label}에 해당하는 testid 요소가 화면에 없음", n, confidence="medium")
            continue
        fail_or_review = "FAIL" if conf in ("high", "medium") else "REVIEW_REQUIRED"

        # 문구
        if n.type == "TEXT" and n.text:
            dt, at = norm(n.text), (norm(el.form.placeholder) if mp.method == "placeholder" else _el_text(el))
            if dt != at and dt != norm(el.text):
                if at in spec or norm(el.text) in spec:
                    found.add("DESIGN-TEXT")
                    out.append(make(
                        "DESIGN-TEXT", RULE_TEXT, cap, rel, "SOURCE_CONFLICT",
                        f"디자인 '{dt}' ↔ 화면 '{at}' — 화면은 기획서 문구와 같음(기획서·디자인 중 무엇이 맞는지 확인)",
                        el=el, expected=dt, actual=at, confidence=conf, target=f"design:{n.id}",
                        evidence=_ev(frame, n, dt) + [Evidence(type="SPECIFICATION", ref="spec_refs", quote=at)]))
                elif dt in page_text:
                    pass  # 같은 글자가 화면 다른 곳에 있음 → 매핑이 어긋난 것, 문구 결함 아님
                else:
                    add("DESIGN-TEXT", RULE_TEXT, fail_or_review,
                        f"디자인 '{dt}' ↔ 화면 '{at}' (매핑 {conf}/{mp.method})", n, el,
                        expected=dt, actual=at, confidence=conf,
                        severity="high" if conf == "high" else "medium")

            # 글꼴
            fs = _num(el.styles.get("fontSize"))
            if n.font_size and fs and abs(fs - n.font_size) > tol.font_size_px:
                add("DESIGN-FONT", RULE_FONT, fail_or_review, f"{label} 글자 크기 디자인 {n.font_size:g}px ↔ 화면 {fs:g}px",
                    n, el, expected=f"{n.font_size:g}px", actual=f"{fs:g}px", confidence=conf)
            w_d, w_a = _weight(n.font_weight), _weight(el.styles.get("fontWeight"))
            if w_d and w_a and abs(w_d - w_a) >= 100:
                add("DESIGN-FONT", RULE_FONT, fail_or_review, f"{label} 글자 굵기 디자인 {w_d:g} ↔ 화면 {w_a:g}",
                    n, el, expected=f"{w_d:g}", actual=f"{w_a:g}", confidence=conf,
                    target=f"design:{n.id}:weight")
            fam = (n.font_family or "").strip().lower()
            if fam and fam not in (el.styles.get("fontFamily") or "").lower():
                add("DESIGN-FONT", RULE_FONT, "REVIEW_REQUIRED",
                    f"{label} 글꼴 '{n.font_family}'가 화면 font-family에 없음(대체 글꼴일 수 있음)",
                    n, el, expected=n.font_family, actual=el.styles.get("fontFamily"), confidence="medium",
                    target=f"design:{n.id}:family")
            # 글자색 (placeholder 색은 계산 스타일에 없어 비교 안 함)
            dc, ac = parse_css_color(n.color), parse_css_color(el.styles.get("color"))
            if mp.method != "placeholder" and dc and ac and dc[3] > 0.99 and ac[3] > 0.99:
                d = delta_e(dc, ac)
                if d > tol.color_delta_e:
                    add("DESIGN-COLOR", RULE_COLOR, fail_or_review,
                        f"{label} 글자색 디자인 {n.color} ↔ 화면 {_css_hex(ac)} (ΔE {d:.1f})", n, el,
                        expected=n.color, actual=_css_hex(ac), confidence=conf)
        elif conf == "high":
            # testid로 매핑된 비글자 레이어(버튼·카드 등): 크기·배경색
            for dim, dv, av in (("너비", n.width, el.bbox.width), ("높이", n.height, el.bbox.height)):
                if abs(dv - av) > tol.size_px:
                    add("DESIGN-SIZE", RULE_SIZE, "FAIL", f"{label} {dim} 디자인 {dv:g}px ↔ 화면 {av:g}px", n, el,
                        expected=f"{dv:g}px", actual=f"{av:g}px", target=f"design:{n.id}:{dim}")
            dc, ac = parse_css_color(n.color), parse_css_color(el.styles.get("backgroundColor"))
            if dc and ac and dc[3] > 0.99 and ac[3] > 0.99 and not n.has_image_fill:
                d = delta_e(dc, ac)
                if d > tol.color_delta_e:
                    add("DESIGN-COLOR", RULE_COLOR, "FAIL", f"{label} 배경색 디자인 {n.color} ↔ 화면 {_css_hex(ac)} (ΔE {d:.1f})",
                        n, el, expected=n.color, actual=_css_hex(ac), target=f"design:{n.id}:bg")
        # 위치(REVIEW만)
        if conf == "high":
            dx, dy = el.bbox.x - n.x, el.bbox.y - n.y
            if max(abs(dx), abs(dy)) > max(tol.position_px, 8):
                add("DESIGN-POSITION", RULE_POS, "REVIEW_REQUIRED",
                    f"{label} 위치 차이 x{dx:+.0f}px y{dy:+.0f}px (디자인 {n.x:.0f},{n.y:.0f} ↔ 화면 {el.bbox.x:.0f},{el.bbox.y:.0f})",
                    n, el, confidence="medium", target=f"design:{n.id}:pos")

    rules = {"DESIGN-TEXT": RULE_TEXT, "DESIGN-FONT": RULE_FONT, "DESIGN-COLOR": RULE_COLOR,
             "DESIGN-SIZE": RULE_SIZE, "DESIGN-POSITION": RULE_POS}
    for cid, rule in rules.items():
        if cid not in found:
            out.append(make(cid, rule, cap, rel, "PASS", f"디자인 프레임 '{frame.name}' 대비 문제없음", target="frame"))
    return out


def _num(v) -> float:
    try:
        return float(str(v).replace("px", ""))
    except (TypeError, ValueError):
        return 0.0


def _css_hex(c) -> str:
    return "#" + "".join(f"{round(x):02X}" for x in c[:3])
