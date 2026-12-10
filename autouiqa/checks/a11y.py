"""접근성 검사 판정 (Phase 3-3, 2026-12-10): 수집 때 돌린 axe-core 결과를 판정으로 옮긴다.

원칙
1) axe "위반(violations)" = FAIL — axe는 확정할 수 있는 것만 위반으로 내고, 근거(규칙·WCAG 태그·실패 이유)가 남음.
   심각도는 axe impact를 따름(critical·serious → high, moderate → medium, minor → low).
2) axe "확인 필요(incomplete)" = REVIEW_REQUIRED — axe도 자동으로 확정 못 한 항목(배경 이미지 위 글자 대비 등).
3) 결과가 없으면(꺼짐·이전 수집·실행 실패) NOT_APPLICABLE.
4) 같은 결함을 두 번 세지 않음: 자체 검사가 이미 보는 규칙(image-alt ↔ IMAGE-ALT)은 자체 검사가 켜져 있으면 뺌.
5) 프로젝트가 끈 규칙(checks.axe_disabled_rules)과 가린 영역 안 요소는 뺌.
"""

from autouiqa.checks.rules import _in_masked, make
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture, CheckResult, Element, Evidence

RULE = "axe-core WCAG 2.0/2.1/2.2 A·AA 자동 규칙"
SEVERITY = {"critical": "high", "serious": "high", "moderate": "medium", "minor": "low"}
COVERED_BY_OWN = {"image-alt": "IMAGE"}  # axe 규칙 → 같은 것을 보는 자체 검사 그룹


def _first_line(s: str | None) -> str:
    if not s:
        return ""
    lines = [x.strip() for x in s.splitlines() if x.strip()]
    # axe 요약은 "다음 중 하나를 수정하세요:" 같은 머리말 + 항목 — 머리말 다음 첫 항목까지
    return " ".join(lines[:2])[:160]


def check_axe(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    if cap.axe is None:
        return [make("A11Y-AXE", RULE, cap, rel, "NOT_APPLICABLE", "접근성 검사 결과 없음(꺼져 있거나 이전 버전 수집)")]
    if cap.axe.error:
        return [make("A11Y-AXE", RULE, cap, rel, "NOT_APPLICABLE", cap.axe.error)]
    disabled = set(config.checks.axe_disabled_rules)
    own_disabled = set(config.checks.disabled)
    out = []
    for status, rules in (("FAIL", cap.axe.violations), ("REVIEW_REQUIRED", cap.axe.incomplete)):
        for rule in rules:
            if rule.id in disabled:
                continue
            own = COVERED_BY_OWN.get(rule.id)
            if own and own not in own_disabled:
                continue
            wcag = ", ".join(t for t in rule.tags if t.startswith("wcag")) or "-"
            ev = [Evidence(type="RULE", ref=rule.help_url or f"axe:{rule.id}", quote=f"[{rule.id}] {rule.help} ({wcag})")]
            shown = 0
            for n in rule.nodes:
                if n.bbox and _in_masked(Element(idx=-1, tag="", selector=n.target, bbox=n.bbox, visible=True,
                                                 scroll={}, styles={}), cap):
                    continue
                shown += 1
                why = _first_line(n.summary)
                res = make("A11Y-AXE", RULE, cap, rel, status,
                           f"[{rule.id}] {rule.help}" + (f" — {why}" if why else "") + f" · {n.target[:80]}",
                           expected="WCAG 자동 규칙 충족", actual=n.html or None,
                           severity=SEVERITY.get(rule.impact or "", "medium"),
                           confidence="high" if status == "FAIL" else "low",
                           evidence=ev, target=f"axe:{rule.id}:{n.target}", group_by_expected=False)
                out.append(res.model_copy(update={"bbox": n.bbox, "selector": n.target}))
            if rule.total_nodes > len(rule.nodes):
                out.append(make("A11Y-AXE", RULE, cap, rel, status,
                                f"[{rule.id}] 같은 규칙 해당 요소 {rule.total_nodes}개 중 {len(rule.nodes)}개만 따로 표시",
                                evidence=ev, target=f"axe:{rule.id}:more", group_by_expected=False))
    if not out:
        out.append(make("A11Y-AXE", RULE, cap, rel, "PASS",
                        f"axe {cap.axe.version} 자동 규칙 위반·확인 필요 없음", target="page"))
    return out
