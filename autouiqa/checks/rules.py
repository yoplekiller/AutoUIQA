"""DOM 규칙 검사 (Phase 1-3, 2026-12-10) — 수집 JSON(Capture)만 읽는다. 브라우저 없음.

원칙(AGENTS 2): 근거가 확실할 때만 FAIL, 의도일 수 있으면 REVIEW_REQUIRED, 판단 재료가 없으면 NOT_APPLICABLE.
결과가 없을 때는 검사마다 PASS 1건(검사한 대상 수 포함)을 남겨 "검사했는데 문제없음"과 "검사 안 함"을 구분한다.
"""

import hashlib
import re
from collections.abc import Callable

from autouiqa.config import ProjectConfig
from autouiqa.models import BBox, Capture, CheckResult, Element, Evidence

CheckFn = Callable[[Capture, ProjectConfig, str], list[CheckResult]]


def fingerprint(check_id: str, screen_id: str, target: str | None, expected: str | None) -> str:
    raw = "|".join([check_id, screen_id, target or "", expected or ""])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def make(check_id: str, rule: str, cap: Capture, cap_rel: str, status: str, message: str, *,
         el: Element | None = None, expected: str | None = None, actual: str | None = None,
         severity: str = "medium", confidence: str = "high", evidence: list[Evidence] | None = None,
         target: str | None = None, group_by_expected: bool = True) -> CheckResult:
    ev = [Evidence(type="RULE", ref=check_id, quote=rule)]
    if cap.screenshot:
        ev.append(Evidence(type="RULE", ref=cap.screenshot, quote="스크린샷 원본"))
    target = target or (el.selector if el else None)
    return CheckResult(
        check_id=check_id, rule=rule, status=status, severity=severity, confidence=confidence,
        screen_id=cap.screen_id, browser=cap.browser, viewport=cap.viewport.name, capture=cap_rel,
        expected=expected, actual=actual, selector=el.selector if el else target,
        bbox=el.bbox if el else None, message=message, evidence=(evidence or []) + ev,
        fingerprint=fingerprint(check_id, cap.screen_id, target, expected if group_by_expected else None),
    )


def _in_masked(el: Element, cap: Capture) -> bool:
    cx, cy = el.bbox.x + el.bbox.width / 2, el.bbox.y + el.bbox.height / 2
    return any(r.x <= cx <= r.x + r.width and r.y <= cy <= r.y + r.height for r in cap.masked_regions)


def _targets(cap: Capture) -> list[Element]:
    # 1px 이하 요소는 화면 낭독기 전용 숨김 패턴(sr-only, "콘텐츠로 건너뛰기" 등) — 눈에 보이는 결함 판정에서 제외
    return [e for e in cap.elements if e.visible and not _in_masked(e, cap)
            and e.bbox.width > 1 and e.bbox.height > 1]


def _label(el: Element) -> str:
    t = el.text or el.name or el.testid or el.selector
    return t if len(t) <= 40 else t[:39] + "…"


def _short(src: str) -> str:
    """메시지용 이미지 이름 — 주소 끝 60자를 자르면 'ttps://…'처럼 깨져 보여 파일 이름만."""
    name = src.split("?")[0].rstrip("/").rsplit("/", 1)[-1] or src
    return name if len(name) <= 60 else name[:59] + "…"


def _num(v: str | None) -> float:
    try:
        return float(str(v).replace("px", ""))
    except (TypeError, ValueError):
        return 0.0


# ── 텍스트 잘림 ─────────────────────────────────────────────
TRUNC_RULE = "글자가 박스보다 넓고(scrollWidth>clientWidth) overflow가 숨김인데 말줄임(ellipsis) 처리가 없으면 잘림"


def check_truncation(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    tol = config.tolerances.size_px
    out, n = [], 0
    for el in _targets(cap):
        if not el.text:
            continue
        sw, cw = el.scroll.get("scrollWidth", 0), el.scroll.get("clientWidth", 0)
        sh, ch = el.scroll.get("scrollHeight", 0), el.scroll.get("clientHeight", 0)
        if cw <= 0 and ch <= 0:  # inline 요소는 client 크기가 0 — 판정 재료 없음
            continue
        n += 1
        ox, oy = el.styles.get("overflowX", ""), el.styles.get("overflowY", "")
        if sw > cw + tol and ox in ("hidden", "clip"):
            if el.styles.get("textOverflow") == "ellipsis":
                continue  # 의도된 말줄임 — PASS로 셈
            out.append(make("TEXT-TRUNCATION", TRUNC_RULE, cap, rel, "FAIL",
                            f"'{_label(el)}' 가로로 잘림 (글자 폭 {sw:.0f}px > 박스 {cw:.0f}px, 말줄임 없음)",
                            el=el, expected=f"글자 폭 ≤ {cw:.0f}px 또는 말줄임", actual=f"{sw:.0f}px", group_by_expected=False,
                            severity="high"))
        elif sh > ch + tol and oy in ("hidden", "clip") and ch > 0:
            # 여러 줄 말줄임(-webkit-line-clamp)은 수집하지 않으므로 의도 여부를 모름 → REVIEW
            out.append(make("TEXT-TRUNCATION", TRUNC_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"'{_label(el)}' 세로로 잘렸을 수 있음 (글 높이 {sh:.0f}px > 박스 {ch:.0f}px) — 여러 줄 말줄임 의도인지 확인",
                            el=el, expected=f"글 높이 ≤ {ch:.0f}px", actual=f"{sh:.0f}px", confidence="medium", group_by_expected=False))
    return out or [make("TEXT-TRUNCATION", TRUNC_RULE, cap, rel, "PASS", f"텍스트 요소 {n}개 잘림 없음")]


# ── 화면 이탈·가로 스크롤 ──────────────────────────────────
HSCROLL_RULE = "문서 전체 폭(scrollWidth)이 화면 폭(clientWidth)보다 넓으면 가로 스크롤 발생"
OFFSCREEN_RULE = "보이는 요소의 박스가 화면 폭 밖으로 나가면 이탈"
MOBILE_VP_RULE = "모바일에서 레이아웃 폭이 기기 폭과 다르면 meta viewport 누락·고정 폭 의심"


def check_layout(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    tol = config.tolerances.position_px
    d = cap.document
    out = []
    if cap.viewport.is_mobile and d.client_width > cap.viewport.width + tol:
        out.append(make("LAYOUT-MOBILE-VIEWPORT", MOBILE_VP_RULE, cap, rel, "FAIL",
                        f"모바일 {cap.viewport.width}px인데 레이아웃 폭 {d.client_width:.0f}px — 화면이 축소돼 보임",
                        expected=f"{cap.viewport.width}px", actual=f"{d.client_width:.0f}px", severity="high", group_by_expected=False,
                        target="document"))
    else:
        out.append(make("LAYOUT-MOBILE-VIEWPORT", MOBILE_VP_RULE, cap, rel,
                        "PASS" if cap.viewport.is_mobile else "NOT_APPLICABLE",
                        "레이아웃 폭 = 기기 폭" if cap.viewport.is_mobile else "모바일 viewport 아님", target="document"))

    hscroll = d.scroll_width > d.client_width + tol
    if hscroll:
        out.append(make("LAYOUT-HSCROLL", HSCROLL_RULE, cap, rel, "FAIL",
                        f"가로 스크롤 발생 (문서 폭 {d.scroll_width:.0f}px > 화면 {d.client_width:.0f}px)",
                        expected=f"≤ {d.client_width:.0f}px", actual=f"{d.scroll_width:.0f}px", severity="high", group_by_expected=False,
                        target="document"))
    else:
        out.append(make("LAYOUT-HSCROLL", HSCROLL_RULE, cap, rel, "PASS", "가로 스크롤 없음", target="document"))

    off = []
    for el in _targets(cap):
        if not (el.text or el.image or el.form or el.role in ("button", "link")):
            continue
        right = el.bbox.x + el.bbox.width
        if el.bbox.width > 0 and (right > d.client_width + tol or el.bbox.x < -tol):
            off.append(el)
    for el in off:
        right = el.bbox.x + el.bbox.width
        # 페이지가 가로로 늘어났으면 이 요소가 원인일 수 있어 FAIL, 아니면 부모가 잘라내는 중(캐러셀·오프캔버스 메뉴일 수 있음) → REVIEW
        status = "FAIL" if hscroll and right > d.client_width + tol else "REVIEW_REQUIRED"
        out.append(make("LAYOUT-OFFSCREEN", OFFSCREEN_RULE, cap, rel, status,
                        f"'{_label(el)}' 화면 밖 (x {el.bbox.x:.0f}~{right:.0f}px, 화면 폭 {d.client_width:.0f}px)"
                        + ("" if status == "FAIL" else " — 가로 스크롤은 없음: 캐러셀·숨김 메뉴인지 확인"),
                        el=el, expected=f"0~{d.client_width:.0f}px 안", actual=f"{el.bbox.x:.0f}~{right:.0f}px", group_by_expected=False,
                        confidence="high" if status == "FAIL" else "medium"))
    if not off:
        out.append(make("LAYOUT-OFFSCREEN", OFFSCREEN_RULE, cap, rel, "PASS", "화면 밖 요소 없음"))
    return out


# ── 깨진 문자·이중 공백 ───────────────────────────────────
BROKEN_RULE = "대체 문자(U+FFFD) 또는 UTF-8이 다른 인코딩으로 읽힌 패턴(예: 'í•œ')이 있으면 깨짐"
SPACE_RULE = "화면에 실제로 보이는 연속 공백(nbsp·pre)은 입력 실수일 수 있음"
# UTF-8 바이트를 cp1252/latin-1로 읽었을 때 생기는 조합: 선두 바이트 문자 + 연속 바이트 문자
_MOJIBAKE = re.compile(r"[Â-ô][\u0080-¿–-›€ŒœŠšŸŽžˆ˜]")


def check_broken_text(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    out, n = [], 0
    for el in _targets(cap):
        texts = [t for t in (el.text, el.name, el.form.placeholder if el.form else None) if t]
        if not texts:
            continue
        n += 1
        joined = " ".join(texts)
        if "�" in joined or len(_MOJIBAKE.findall(joined)) >= 2:
            if any(w and w in joined for w in config.dictionary):
                continue
            out.append(make("TEXT-BROKEN-CHAR", BROKEN_RULE, cap, rel, "FAIL",
                            f"깨진 문자: '{joined[:40]}'", el=el, actual=joined[:80], severity="high"))
        if el.double_space:
            out.append(make("TEXT-DOUBLE-SPACE", SPACE_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"'{_label(el)}'에 연속 공백이 보임", el=el, actual=el.text[:80],
                            severity="low", confidence="medium"))
    if not any(r.check_id == "TEXT-BROKEN-CHAR" for r in out):
        out.append(make("TEXT-BROKEN-CHAR", BROKEN_RULE, cap, rel, "PASS", f"텍스트 {n}개 깨진 문자 없음"))
    return out


# ── 이미지 ────────────────────────────────────────────────
IMG_LOAD_RULE = "이미지 원본 크기가 0(로드 실패)이거나 이미지 요청이 4xx/5xx면 깨짐"
IMG_RATIO_RULE = "object-fit이 fill(기본값)일 때 표시 비율이 원본 비율과 허용치 이상 다르면 왜곡"
ALT_RULE = "img에 alt 속성이 없으면 FAIL, 빈 alt는 장식 이미지일 수 있어 REVIEW"


def check_images(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    out = []
    imgs = [e for e in cap.elements if e.image and not _in_masked(e, cap)]
    if not imgs:
        return [make(c, r, cap, rel, "NOT_APPLICABLE", "이미지 없음")
                for c, r in (("IMAGE-LOAD", IMG_LOAD_RULE), ("IMAGE-RATIO", IMG_RATIO_RULE), ("IMAGE-ALT", ALT_RULE))]
    http_err = {n.url: n.status for n in cap.network if n.kind == "http_error" and n.resource_type == "image"}
    blocked = {n.url for n in cap.network if n.kind == "blocked"}
    found = {"IMAGE-LOAD": False, "IMAGE-RATIO": False, "IMAGE-ALT": False}
    tol = config.tolerances.image_ratio

    for el in imgs:
        img = el.image
        src = img.src or ""
        # 로드
        if src in blocked:
            found["IMAGE-LOAD"] = True
            out.append(make("IMAGE-LOAD", IMG_LOAD_RULE, cap, rel, "BLOCKED",
                            f"허용 도메인 밖 이미지라 수집기가 막음 — 판정 못 함 ({src[:60]})", el=el, actual=src))
        elif src in http_err or (img.complete and img.natural_width == 0 and el.visible):
            found["IMAGE-LOAD"] = True
            st = http_err.get(src)
            out.append(make("IMAGE-LOAD", IMG_LOAD_RULE, cap, rel, "FAIL",
                            f"이미지 로드 실패{f' (HTTP {st})' if st else ''}: {_short(src)}", el=el,
                            expected="이미지 표시", actual=f"HTTP {st}" if st else "원본 크기 0", severity="high",
                            target=src))
        elif not img.complete and el.visible:
            found["IMAGE-LOAD"] = True
            out.append(make("IMAGE-LOAD", IMG_LOAD_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"이미지가 수집 시점에 아직 로드 안 됨(지연 로딩일 수 있음): {_short(src)}", el=el,
                            confidence="low"))
        # 비율
        nw, nh, bw, bh = img.natural_width, img.natural_height, el.bbox.width, el.bbox.height
        # SVG는 제외: viewBox가 있으면 늘려도 비율을 유지(meet)하고, WebKit은 원본 크기 대신 표시 크기를 보고함
        is_svg = src.lower().split("?")[0].endswith(".svg") or src.startswith("data:image/svg")
        if el.visible and not is_svg and nw > 0 and nh > 0 and bw >= 4 and bh >= 4:
            fit = el.styles.get("objectFit", "fill")
            diff = abs((bw / bh) / (nw / nh) - 1)
            if fit == "fill" and diff > tol:
                found["IMAGE-RATIO"] = True
                out.append(make("IMAGE-RATIO", IMG_RATIO_RULE, cap, rel, "FAIL",
                                f"이미지 비율 왜곡 {diff:.0%} (원본 {nw}×{nh} → 표시 {bw:.0f}×{bh:.0f}, object-fit: fill)",
                                el=el, expected=f"비율 {nw / nh:.2f}", actual=f"비율 {bw / bh:.2f}", target=src))
        # alt
        if el.role in ("presentation", "none"):
            continue
        if not img.has_alt_attr:
            found["IMAGE-ALT"] = True
            out.append(make("IMAGE-ALT", ALT_RULE, cap, rel, "FAIL", f"alt 속성 없음: {_short(src)}", el=el,
                            expected="alt 속성", actual="없음", severity="low", target=src))
        elif not (img.alt or "").strip() and not el.name:
            found["IMAGE-ALT"] = True
            out.append(make("IMAGE-ALT", ALT_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"빈 alt — 장식 이미지인지 확인: {_short(src)}", el=el, severity="low",
                            confidence="medium", target=src))
    rules = {"IMAGE-LOAD": IMG_LOAD_RULE, "IMAGE-RATIO": IMG_RATIO_RULE, "IMAGE-ALT": ALT_RULE}
    for cid, hit in found.items():
        if not hit:
            out.append(make(cid, rules[cid], cap, rel, "PASS", f"이미지 {len(imgs)}개 문제없음"))
    return out


# ── 런타임 오류(콘솔·네트워크) ─────────────────────────────
_RESOURCE_LOG = re.compile(r"Failed to load resource|net::ERR_|Cannot load image|Failed to load")
RUNTIME_RULE = "처리되지 않은 JS 오류·5xx는 FAIL, console.error·4xx(이미지 제외)는 원인 확인이 필요해 REVIEW"


def check_runtime(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    out = []
    for e in cap.page_errors:
        out.append(make("RUNTIME-ERROR", RUNTIME_RULE, cap, rel, "FAIL", f"처리되지 않은 JS 오류: {e[:100]}",
                        actual=e[:300], severity="high", target=e[:80]))
    for c in cap.console:
        # "Failed to load resource" 류는 브라우저가 네트워크 실패를 콘솔에 다시 찍은 것 — 아래 network로 이미 판정
        if c.type == "error" and not _RESOURCE_LOG.search(c.text):
            out.append(make("RUNTIME-ERROR", RUNTIME_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"console.error: {c.text[:100]}", actual=c.text[:300], confidence="medium",
                            target=c.text[:80]))
    for n in cap.network:
        if n.kind == "http_error" and n.resource_type != "image":
            status = "FAIL" if (n.status or 0) >= 500 else "REVIEW_REQUIRED"
            out.append(make("RUNTIME-ERROR", RUNTIME_RULE, cap, rel, status, f"HTTP {n.status}: {n.url[-80:]}",
                            actual=f"HTTP {n.status}", severity="high" if status == "FAIL" else "medium",
                            target=n.url))
        elif n.kind == "failed":
            out.append(make("RUNTIME-ERROR", RUNTIME_RULE, cap, rel, "REVIEW_REQUIRED",
                            f"요청 실패({n.detail}): {n.url[-80:]}", actual=n.detail, confidence="medium",
                            target=n.url))
    return out or [make("RUNTIME-ERROR", RUNTIME_RULE, cap, rel, "PASS", "JS·네트워크 오류 없음")]


DOM_CHECKS: dict[str, CheckFn] = {
    "TEXT-TRUNCATION": check_truncation,
    "LAYOUT": check_layout,
    "TEXT-BROKEN-CHAR": check_broken_text,
    "IMAGE": check_images,
    "RUNTIME-ERROR": check_runtime,
}
