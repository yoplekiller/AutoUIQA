"""반응형 검사 (Phase 3-2, 2026-12-10): 화면 폭마다 글자 겹침·터치 영역 크기.

원칙
1) 둘 다 REVIEW_REQUIRED — 겹침은 의도(배지·장식)일 수 있고, 터치 영역은 WCAG 예외(같은 기능의 다른 컨트롤,
   필수 표현, 브라우저 기본 컨트롤)를 자동으로 확정할 수 없음.
2) 글자 겹침은 요소 박스가 아니라 글자가 그려진 줄 영역(text_rects)끼리 — 줄 간격·여백으로 인한 가짜 겹침 제외.
3) fixed·sticky 안의 요소(전체 스크린샷에서 다른 내용 위에 겹쳐 보이는 게 정상), 가린 영역, 1px 이하 요소는 제외.
4) 수집값에 text_rects가 없으면(이전 버전 수집) 글자 겹침은 NOT_APPLICABLE.
"""

from autouiqa.checks.rules import _in_masked, _label, make
from autouiqa.config import ProjectConfig
from autouiqa.models import BBox, Capture, CheckResult, Element

RULE_OVERLAP = "서로 다른 요소의 글자 줄 영역이 겹침(가로 4px 이상 + 세로로 작은 줄 높이의 절반 이상) — fixed·sticky 제외"
RULE_TOUCH = ("WCAG 2.2 2.5.8 최소 터치 영역 24×24 CSS px — 예외: 문장 속 링크, "
              "24px 원 간격 안에 다른 터치 대상 없음, 브라우저 기본 컨트롤(라벨 있는 체크박스·라디오)")
MIN_OVERLAP_W = 4.0  # 맞닿거나 1~2px 스치는 건 겹침 아님
MIN_OVERLAP_H = 0.5  # 작은 줄 높이 대비
MIN_TARGET = 24.0
TOUCH_ROLES = {"button", "link", "checkbox", "radio", "switch", "tab", "menuitem", "option", "slider", "combobox"}


def _inter(a: BBox, b: BBox) -> float:
    w = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    h = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    return w * h if w > 0 and h > 0 else 0.0


def _usable(el: Element, cap: Capture) -> bool:
    return (el.visible and not el.fixed and not _in_masked(el, cap)
            and el.bbox.width > 1 and el.bbox.height > 1)


def check_text_overlap(cap: Capture, rel: str) -> list[CheckResult]:
    if not any(e.text for e in cap.elements):
        return []
    if not any(e.text_rects for e in cap.elements):
        return [make("LAYOUT-TEXT-OVERLAP", RULE_OVERLAP, cap, rel, "NOT_APPLICABLE",
                     "수집값에 글자 줄 영역이 없음(이전 버전 수집) — 다시 수집 필요")]
    els = [e for e in cap.elements if e.text_rects and _usable(e, cap)]
    rects = sorted(((r, e) for e in els for r in e.text_rects), key=lambda t: t[0].y)
    found: dict[tuple[int, int], tuple[Element, Element, float]] = {}
    active: list[tuple[BBox, Element]] = []
    for r, e in rects:  # y로 정렬해 아래쪽 끝이 지난 줄은 빼며 비교
        active = [(ar, ae) for ar, ae in active if ar.y + ar.height > r.y]
        for ar, ae in active:
            if ae.idx == e.idx:
                continue
            iw = min(r.x + r.width, ar.x + ar.width) - max(r.x, ar.x)
            ih = min(r.y + r.height, ar.y + ar.height) - max(r.y, ar.y)
            if iw >= MIN_OVERLAP_W and ih >= MIN_OVERLAP_H * min(r.height, ar.height):
                key = (min(ae.idx, e.idx), max(ae.idx, e.idx))
                if key not in found or iw > found[key][2]:
                    found[key] = (ae, e, iw)
        active.append((r, e))

    out = []
    for a, b, iw in found.values():
        a, b = sorted((a, b), key=lambda x: x.selector)
        res = make("LAYOUT-TEXT-OVERLAP", RULE_OVERLAP, cap, rel, "REVIEW_REQUIRED",
                   f"'{_label(a)}'와 '{_label(b)}' 글자가 겹침(가로 {iw:.0f}px) — 화면 폭 {cap.viewport.width}px",
                   el=a, actual=f"가로 {iw:.0f}px 겹침", target=f"{a.selector} | {b.selector}", group_by_expected=False)
        x0, y0 = min(a.bbox.x, b.bbox.x), min(a.bbox.y, b.bbox.y)
        x1 = max(a.bbox.x + a.bbox.width, b.bbox.x + b.bbox.width)
        y1 = max(a.bbox.y + a.bbox.height, b.bbox.y + b.bbox.height)
        out.append(res.model_copy(update={"bbox": BBox(x=x0, y=y0, width=x1 - x0, height=y1 - y0)}))
    if not out:
        out.append(make("LAYOUT-TEXT-OVERLAP", RULE_OVERLAP, cap, rel, "PASS", "겹친 글자 없음", target="page"))
    return out


def _is_target(el: Element) -> bool:
    if el.form and el.form.type == "hidden":
        return False
    return el.tag in ("a", "button", "input", "select", "textarea") or (el.role or "") in TOUCH_ROLES


def check_touch_targets(cap: Capture, rel: str) -> list[CheckResult]:
    # fixed 안의 버튼도 손가락으로 누름 — fixed 제외는 글자 겹침에만 적용
    targets = [e for e in cap.elements if _is_target(e) and e.visible and not e.clipped and not _in_masked(e, cap)
               and e.bbox.width > 1 and e.bbox.height > 1]
    # 간격 예외 판정에는 fixed 안의 대상도 이웃으로 셈(실제로 손가락이 닿을 수 있음)
    neighbours = [e for e in cap.elements if _is_target(e) and e.visible and e.bbox.width > 1 and e.bbox.height > 1]
    if not targets:
        return []
    out = []
    for el in targets:
        b = el.bbox
        if b.width >= MIN_TARGET and b.height >= MIN_TARGET:
            continue
        if el.inline_in_text:
            continue
        if el.tag == "input" and el.form and el.form.type in ("checkbox", "radio") and el.name:
            continue  # 라벨로도 누를 수 있는 기본 컨트롤
        crowded = [n for n in neighbours if n.idx != el.idx and _too_close(b, n.bbox)
                   and not _contains(n.bbox, b) and not _contains(b, n.bbox)]
        if not crowded:
            continue  # 간격 예외: 24px 원이 다른 대상·다른 작은 대상의 원과 안 겹침
        near = crowded[0].name or _label(crowded[0])
        out.append(make("A11Y-TOUCH-TARGET", RULE_TOUCH, cap, rel, "REVIEW_REQUIRED",
                        f"'{el.name or _label(el)}' 터치 영역 {b.width:.0f}×{b.height:.0f}px < 24×24, 가까이 '{near}' 있음",
                        el=el, expected="24×24px 이상", actual=f"{b.width:.0f}×{b.height:.0f}px",
                        group_by_expected=False))
    if not out:
        out.append(make("A11Y-TOUCH-TARGET", RULE_TOUCH, cap, rel, "PASS",
                        f"터치 대상 {len(targets)}개 모두 기준 충족 또는 예외", target="page"))
    return out


def _small(b: BBox) -> bool:
    return b.width < MIN_TARGET or b.height < MIN_TARGET


def _too_close(b: BBox, n: BBox) -> bool:
    """WCAG 2.5.8 간격 예외의 반대: b 중심의 지름 24 원이 대상 n과 겹치거나, n도 작으면 n의 원과 겹침."""
    r = MIN_TARGET / 2
    cx, cy = b.x + b.width / 2, b.y + b.height / 2
    dx = max(n.x - cx, 0, cx - (n.x + n.width))  # 원 중심에서 사각형까지 거리
    dy = max(n.y - cy, 0, cy - (n.y + n.height))
    if dx * dx + dy * dy < r * r:
        return True
    if _small(n):
        nx, ny = n.x + n.width / 2, n.y + n.height / 2
        return (cx - nx) ** 2 + (cy - ny) ** 2 < (2 * r) ** 2
    return False


def _contains(outer: BBox, inner: BBox) -> bool:
    return (outer.x <= inner.x + 0.5 and outer.y <= inner.y + 0.5
            and outer.x + outer.width >= inner.x + inner.width - 0.5
            and outer.y + outer.height >= inner.y + inner.height - 0.5)


def check_responsive(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    return check_text_overlap(cap, rel) + check_touch_targets(cap, rel)
