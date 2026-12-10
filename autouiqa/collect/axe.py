"""접근성 자동 검사 실행 (Phase 3-3, 2026-12-10): 함께 넣어 둔 axe-core를 페이지에서 돌려 결과를 capture에 남긴다.

- 네트워크로 받지 않는다. 넣기 전에 파일 해시를 확인(바뀌었으면 실행 안 함).
- 스크린샷·DOM 수집이 끝난 뒤 실행 — axe가 페이지에 스크립트를 더해도 증빙에는 영향 없음.
- 검사 범위는 WCAG 2.0/2.1/2.2 A·AA 규칙. 가린 영역(masks)은 검사 제외.
- 요소 HTML 조각은 개인정보가 섞일 수 있어 마스킹 + 200자로 자름.
"""

import hashlib
from functools import lru_cache
from pathlib import Path

from autouiqa.collect.safety import mask_sensitive
from autouiqa.models import AxeResult

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "axe-core"
AXE_VERSION = "4.14.1"
AXE_SHA256 = "29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c"
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
MAX_NODES = 20  # 규칙 하나에서 남길 요소 수

_RUN_JS = """
async ([tags, exclude, maxNodes]) => {
  const context = exclude.length ? { include: [document], exclude: exclude.map((s) => [s]) } : document;
  const res = await axe.run(context, { runOnly: { type: "tag", values: tags }, resultTypes: ["violations", "incomplete"] });
  const sx = window.scrollX, sy = window.scrollY;
  const pack = (items) => items.map((r) => ({
    id: r.id, impact: r.impact, help: r.help, help_url: r.helpUrl, tags: r.tags,
    total_nodes: r.nodes.length,
    nodes: r.nodes.slice(0, maxNodes).map((n) => {
      const sel = n.target.map(String).join(" >>> ");
      let bbox = null;
      try {
        const el = n.target.length === 1 ? document.querySelector(String(n.target[0])) : null;
        if (el) { const b = el.getBoundingClientRect(); bbox = { x: b.left + sx, y: b.top + sy, width: b.width, height: b.height }; }
      } catch (e) {}
      return { target: sel, html: (n.html || "").slice(0, 400), summary: n.failureSummary || null, bbox };
    }),
  }));
  return { version: axe.version, violations: pack(res.violations), incomplete: pack(res.incomplete) };
}
"""


class AxeUnavailable(Exception):
    pass


@lru_cache(maxsize=1)
def _sources() -> tuple[str, str]:
    js = VENDOR / "axe.min.js"
    if not js.exists():
        raise AxeUnavailable("axe-core 파일 없음(autouiqa/vendor/axe-core/axe.min.js)")
    data = js.read_bytes()
    if hashlib.sha256(data).hexdigest() != AXE_SHA256:
        raise AxeUnavailable("axe-core 파일 해시가 기록과 다름 — 실행 안 함(vendor/axe-core/README.md 확인)")
    return data.decode("utf-8"), (VENDOR / "ko.json").read_text(encoding="utf-8")


def run_axe(page, mask_selectors: list[str]) -> AxeResult:
    try:
        src, ko = _sources()
        if not page.evaluate("() => typeof window.axe === 'object' && !!window.axe.run"):
            page.evaluate(src)  # 문자열 식으로 평가 — 페이지 CSP와 무관(인라인 script 태그를 넣지 않음)
        page.evaluate(f"() => axe.configure({{ locale: {ko} }})")
        raw = page.evaluate(_RUN_JS, [WCAG_TAGS, mask_selectors, MAX_NODES])
    except AxeUnavailable as e:
        return AxeResult(error=str(e))
    except Exception as e:  # 페이지 쪽 오류는 수집 실패로 만들지 않고 기록만
        return AxeResult(error=mask_sensitive(f"axe 실행 실패: {type(e).__name__}: {str(e).splitlines()[0][:200]}"))
    for group in (raw["violations"], raw["incomplete"]):
        for rule in group:
            for n in rule["nodes"]:
                n["html"] = (mask_sensitive(n["html"]) or "")[:200]
                n["summary"] = mask_sensitive(n["summary"])
    return AxeResult.model_validate(raw)
