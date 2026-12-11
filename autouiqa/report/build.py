"""결함 묶음 + 증빙 + HTML/JSON 리포트 (Phase 1-4·1-5, 2026-12-10).

입력: run 폴더(run.json, capture JSON, checks.json). 출력: evidence/*.png, defects.json, report.html.
- 같은 fingerprint(FAIL·REVIEW)는 한 결함으로 묶는다. 묶음 판정은 가장 나쁜 것(FAIL > REVIEW).
- 화면에서 수집한 글자는 신뢰할 수 없는 입력 → HTML에는 전부 escape해서 넣는다.
- 리포트는 외부 파일(CDN·폰트)을 부르지 않는 단일 HTML. 이미지는 같은 run 폴더의 상대 경로.
"""

import html
import json
import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from autouiqa import __version__
from autouiqa.models import Capture, CheckReport, CheckResult, Evidence, RunManifest
from autouiqa.report.evidence import make_evidence

ORDER = {"FAIL": 0, "SOURCE_CONFLICT": 1, "REVIEW_REQUIRED": 2}  # 리포트에 카드로 올리는 판정
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}


class Occurrence(BaseModel):
    browser: str
    viewport: str
    status: str
    url: str
    capture: str
    screenshot: str | None
    evidence_image: str | None
    evidence_note: str | None
    actual: str | None
    message: str


class Defect(BaseModel):
    defect_id: str  # D-001 …
    fingerprint: str
    status: str
    check_id: str
    severity: str
    confidence: str
    screen_id: str
    screen_name: str
    title: str
    rule: str
    expected: str | None
    selector: str | None
    evidence: list[Evidence]
    occurrences: list[Occurrence]
    repro: list[str]
    requirement_ids: list[str] = []  # AutoTC 연동(Phase 5)
    tc_ids: list[str] = []


def image_steps(run_dir: Path) -> list[str]:
    """이미지 분석 실행에 사람이 입력한 재현 절차(앞의 '1.'·'2)' 번호는 뗌). 없으면 빈 목록 — 지어내지 않는다."""
    p = run_dir / "image_meta.json"
    if not p.exists():
        return []
    steps = json.loads(p.read_text(encoding="utf-8")).get("meta", {}).get("steps") or []
    return [re.sub(r"^\s*\d+\s*[.)]\s*", "", x).strip() for x in steps if x.strip()]


def build_defects(run_dir: Path, report: CheckReport) -> list[Defect]:
    caps: dict[str, Capture] = {}
    groups: dict[str, list[CheckResult]] = {}
    for r in report.results:
        if r.status in ORDER:
            groups.setdefault(r.fingerprint, []).append(r)

    def cap_of(rel):
        if rel not in caps:
            caps[rel] = Capture.model_validate_json((run_dir / rel).read_text(encoding="utf-8"))
        return caps[rel]

    worst = {fp: min(rs, key=lambda x: (ORDER[x.status], SEV_ORDER[x.severity])) for fp, rs in groups.items()}
    ordered = sorted(groups, key=lambda fp: (ORDER[worst[fp].status], SEV_ORDER[worst[fp].severity],
                                              worst[fp].screen_id, worst[fp].check_id))
    verified: dict[str, bool] = {}
    defects = []
    for n, fp in enumerate(ordered, 1):
        rs = sorted(groups[fp], key=lambda x: (ORDER[x.status], x.browser, x.viewport))
        w = worst[fp]
        did = f"D-{n:03d}"
        occ = []
        for r in rs:
            cap = cap_of(r.capture)
            img = make_evidence(run_dir, cap, r, f"evidence/{did}_{r.browser}_{r.viewport}.png", verified)
            occ.append(Occurrence(browser=r.browser, viewport=r.viewport, status=r.status, url=cap.url,
                                  capture=r.capture, screenshot=cap.screenshot, evidence_image=img.path,
                                  evidence_note=img.note, actual=r.actual, message=r.message))
        cap0 = cap_of(w.capture)
        vp = cap0.viewport
        repro = [
            f"{w.browser} ({cap0.browser_version or '버전 미기록'}, Playwright 에뮬레이션) 실행",
            f"화면 크기 {vp.width}×{vp.height}" + (" 모바일 에뮬레이션" if vp.is_mobile else ""),
            f"{cap0.url} 접속" + (f" (상태: {cap0.state})" if cap0.state else ""),
        ]
        if w.selector:
            repro.append(f"요소 확인: {w.selector}")
        if cap0.browser == "image":  # 사람이 캡처한 이미지: 브라우저 재현 정보는 사실이 아님 → 입력된 재현 절차만
            repro = image_steps(run_dir)
        defects.append(Defect(
            defect_id=did, fingerprint=fp, status=w.status, check_id=w.check_id, severity=w.severity,
            confidence=w.confidence, screen_id=w.screen_id, screen_name=cap0.screen_name, title=w.message,
            rule=w.rule, expected=w.expected, selector=w.selector,
            evidence=[e for e in w.evidence if e.type != "RULE" or not e.ref.endswith(".png")],
            occurrences=occ, repro=repro,
            requirement_ids=sorted({x for r in rs for x in r.requirement_ids}),
            tc_ids=sorted({x for r in rs for x in r.tc_ids})))
    return defects


# ── HTML ────────────────────────────────────────────────────
CSS = """
body{font-family:system-ui,-apple-system,'Segoe UI','Malgun Gothic',sans-serif;margin:0;background:#f6f7f9;color:#1f2328}
header{background:#fff;border-bottom:1px solid #d0d7de;padding:20px 32px}
h1{font-size:20px;margin:0 0 6px} .meta{color:#57606a;font-size:13px}
main{padding:20px 32px;max-width:1200px}
.notice{background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:10px 14px;font-size:13px;margin:12px 0}
.counts{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
.count{background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:8px 14px;font-size:13px}
.count b{display:block;font-size:20px}
.card{background:#fff;border:1px solid #d0d7de;border-left:5px solid #888;border-radius:6px;margin:14px 0;padding:14px 18px}
.card.FAIL{border-left-color:#dc2626} .card.REVIEW_REQUIRED{border-left-color:#ea8c00}
.badge{display:inline-block;font-size:12px;padding:1px 8px;border-radius:10px;margin-right:6px;background:#eaeef2}
.badge.FAIL{background:#fde2e2;color:#a40e26} .badge.REVIEW_REQUIRED{background:#fff1d6;color:#8a4b00}
.card.SOURCE_CONFLICT{border-left-color:#7c3aed} .badge.SOURCE_CONFLICT{background:#ede4ff;color:#5b21b6}
.title{font-size:15px;font-weight:600;margin:6px 0}
table.kv{border-collapse:collapse;font-size:13px;margin:8px 0} table.kv td{padding:3px 10px 3px 0;vertical-align:top}
table.kv td:first-child{color:#57606a;white-space:nowrap}
.quote{background:#f6f8fa;border-left:3px solid #8c959f;padding:4px 10px;font-size:13px;margin:4px 0}
.occ{display:flex;flex-wrap:wrap;gap:12px;margin-top:8px}
.occ figure{margin:0;font-size:12px;color:#57606a;max-width:380px}
.occ img{max-width:380px;max-height:300px;border:1px solid #d0d7de;display:block}
details{margin:8px 0;font-size:13px} code{font-size:12px;background:#f6f8fa;padding:1px 4px;border-radius:3px}
table.grid{border-collapse:collapse;font-size:12px;background:#fff} table.grid th,table.grid td{border:1px solid #d0d7de;padding:4px 8px;text-align:center}
.filter{font-size:13px;margin:8px 0} .filter label{margin-right:12px}
"""

JS = """
document.querySelectorAll('.filter input').forEach(cb=>cb.addEventListener('change',()=>{
  const on=[...document.querySelectorAll('.filter input:checked')].map(x=>x.value);
  document.querySelectorAll('.card').forEach(c=>c.style.display=on.includes(c.dataset.status)?'':'none');
}));
"""

COUNT_ORDER = ["FAIL", "REVIEW_REQUIRED", "BLOCKED", "SKIPPED", "SOURCE_CONFLICT", "PASS", "NOT_APPLICABLE"]
STATUS_KO = {"FAIL": "결함", "REVIEW_REQUIRED": "확인 필요", "PASS": "통과", "NOT_APPLICABLE": "해당 없음",
             "SKIPPED": "건너뜀", "BLOCKED": "판정 불가", "SOURCE_CONFLICT": "근거 충돌"}


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def _card(d: Defect) -> str:
    where = ", ".join(sorted({f"{o.browser}/{o.viewport}" for o in d.occurrences}))
    rows = [("규칙", f"<code>{e(d.check_id)}</code> {e(d.rule)}"),
            ("화면", f"{e(d.screen_name)} (<code>{e(d.screen_id)}</code>)"),
            ("발생", f"{len(d.occurrences)}곳 — {e(where)}"),
            ("심각도·신뢰도", f"{e(d.severity)} · {e(d.confidence)}")]
    if d.expected:
        rows.append(("기대", e(d.expected)))
    actuals = sorted({o.actual for o in d.occurrences if o.actual})
    if actuals:
        rows.append(("실제", "<br>".join(e(a) for a in actuals[:5])))
    if d.selector:
        rows.append(("요소", f"<code>{e(d.selector)}</code>"))
    if d.requirement_ids:
        rows.append(("요구사항·TC", e(", ".join(d.requirement_ids)) + (f" · TC {e(', '.join(d.tc_ids))}" if d.tc_ids else "")))
    kv = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows)
    quotes = "".join(f'<div class="quote"><b>{e(ev.type)}</b> {e(ev.ref)}<br>{e(ev.quote)}</div>'
                     for ev in d.evidence if ev.type != "RULE")
    figs = []
    varied = len({o.message for o in d.occurrences}) > 1  # 화면 크기마다 수치가 다르면 각 이미지 아래에 표시
    for o in d.occurrences:
        own = f"<br>{e(o.message)}" if varied else ""
        if o.evidence_image:
            figs.append(f'<figure><a href="{e(o.evidence_image)}"><img src="{e(o.evidence_image)}" loading="lazy" '
                        f'alt="{e(d.defect_id)} {e(o.browser)} {e(o.viewport)} 증빙"></a>'
                        f'<figcaption>{e(o.browser)}/{e(o.viewport)} · <a href="{e(o.screenshot)}">원본</a>{own}</figcaption></figure>')
        else:
            link = f' · <a href="{e(o.screenshot)}">원본</a>' if o.screenshot else ""
            figs.append(f"<figure>{e(o.browser)}/{e(o.viewport)}: {e(o.evidence_note)}{link}{own}</figure>")
    repro = "".join(f"<li>{e(x)}</li>" for x in d.repro)
    return (f'<section class="card {e(d.status)}" data-status="{e(d.status)}" id="{e(d.defect_id)}">'
            f'<span class="badge {e(d.status)}">{e(STATUS_KO.get(d.status, d.status))}</span>'
            f'<span class="badge">{e(d.defect_id)}</span><div class="title">{e(d.title)}</div>'
            f'<table class="kv">{kv}</table>{quotes}<div class="occ">{"".join(figs)}</div>'
            + (f'<details><summary>재현 정보</summary><ol>{repro}</ol></details></section>' if d.repro else
             '<details><summary>재현 정보</summary><p>재현 절차 입력 없음(지어내지 않음)</p></details></section>'))


def _coverage_table(report: CheckReport, shared: dict[str, str] | None = None) -> str:
    """검사 × (화면/브라우저/viewport) 판정표 — 결함이 없는 곳도 '검사했다'는 것을 보여 줌."""
    cols = sorted({(r.screen_id, r.browser, r.viewport) for r in report.results})
    checks = sorted({r.check_id for r in report.results})
    cell: dict[tuple, list[str]] = {}
    for r in report.results:
        cell.setdefault((r.check_id, r.screen_id, r.browser, r.viewport), []).append(r.status)
    pri = ["FAIL", "REVIEW_REQUIRED", "BLOCKED", "SKIPPED", "SOURCE_CONFLICT", "PASS", "NOT_APPLICABLE"]
    head = "".join(f"<th>{e(s)}<br>{e(b)}/{e(v)}</th>" for s, b, v in cols)
    body = []
    for c in checks:
        tds = []
        for s, b, v in cols:
            sts = cell.get((c, s, b, v), [])
            top = min(sts, key=pri.index) if sts else None
            src = (shared or {}).get(f"{s}/{b}_{v}.json")
            if not sts and src:
                tds.append(f'<td title="같은 페이지 — {e(src)}에서 검사">공유</td>')
                continue
            n = sum(1 for x in sts if x == top)
            tds.append(f"<td>{e(STATUS_KO.get(top, top)) if top else '-'}{f' {n}' if top in ORDER and n > 1 else ''}</td>")
        body.append(f"<tr><th>{e(c)}</th>{''.join(tds)}</tr>")
    return f'<table class="grid"><tr><th>검사</th>{head}</tr>{"".join(body)}</table>'


def _trace_table(report: CheckReport) -> str:
    """AutoTC 요구사항별 화면 문구 검증 결과 — 연결 안 된 요구사항은 '화면 문구로 검증 안 함'으로만 표시."""
    if not report.traceability:
        return ""
    rows = []
    for t in report.traceability:
        if t["quotes"]:
            res = "<br>".join(f"“{e(q['quote'][:60])}” — " + ", ".join(
                f"{e(STATUS_KO.get(k, k))} {v}" for k, v in sorted(q["counts"].items())) for q in t["quotes"])
        else:
            res = '<span class="meta">화면 문구로 검증 안 함(이 실행에서 연결된 문구 없음)</span>'
        rows.append(f"<tr><td><code>{e(t['requirement_id'])}</code></td><td>{e(t['text'])}</td>"
                    f"<td>{e(', '.join(t['tc_ids']))}</td><td>{res}</td></tr>")
    linked = sum(1 for t in report.traceability if t["quotes"])
    return (f'<details><summary>AutoTC 요구사항 추적 — {len(report.traceability)}개 중 {linked}개가 화면 문구와 연결</summary>'
            '<table class="cov"><tr><th>요구사항</th><th>원문</th><th>TC</th><th>화면 문구 검사(개별 결과 수)</th></tr>'
            + "".join(rows) + "</table></details>")


def render_html(manifest: RunManifest, report: CheckReport, defects: list[Defect]) -> str:
    n_fail = sum(1 for d in defects if d.status == "FAIL")
    n_rev = sum(1 for d in defects if d.status == "REVIEW_REQUIRED")
    n_conf = sum(1 for d in defects if d.status == "SOURCE_CONFLICT")
    counts = "".join(f'<div class="count">{e(STATUS_KO.get(k, k))} (개별)<b>{v}</b></div>'
                     for k, v in sorted(report.counts.items(), key=lambda kv: COUNT_ORDER.index(kv[0])
                                        if kv[0] in COUNT_ORDER else 99))
    warn = "" if report.config_matches_run else \
        '<div class="notice">⚠ 수집할 때와 검사할 때 설정 파일이 다릅니다. 결과 해석에 주의하세요.</div>'
    ai = report.ai_usage
    ai_note = (f'<div class="notice">AI 참고 의견이 붙어 있습니다({e(ai["provider"])}, 호출 {ai["calls"]}회, '
               f'비용 {e(str(ai["cost_krw"]) + "원" if ai["cost_krw"] is not None else ai["cost_note"])}). '
               'AI는 판정을 바꾸지 않았습니다 — 근거의 AI_SUGGESTED 항목은 참고용.</div>') if ai else ""
    pairs = sorted({(a.split("/")[0], b.split("/")[0]) for a, b in manifest.shared.items()})
    shared_note = (f'<p class="meta">같은 페이지(주소·준비 단계 같음)는 한 번만 열고 공유: '
                   + ", ".join(f"{e(x)} → {e(y)}" for x, y in pairs)
                   + ". 페이지 단위 검사(잘림·레이아웃·이미지·오류)는 먼저 연 화면에서 1번, 기획서·디자인 대조는 화면마다."
                   + (f" 실제 페이지 열기 {manifest.page_loads}회." if manifest.page_loads is not None else "")
                   + "</p>") if pairs else ""
    cards = "".join(_card(d) for d in defects) or "<p>결함·확인 필요 항목이 없습니다.</p>"
    image_run = any(r.browser == "image" for r in report.results)
    lead = ("사람이 캡처한 이미지를 분석한 결과입니다. 글자는 OCR로 읽은 값(오독 가능)이고, 이미지로 확인할 수 없는 항목은 '해당 없음'입니다."
            if image_run else "모바일·WebKit 결과는 Playwright 에뮬레이션입니다(실기기·실제 Safari 아님).")
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AutoUI QA 리포트 — {e(manifest.project)} {e(manifest.run_id)}</title><style>{CSS}</style></head>
<body><header><h1>AutoUI QA 리포트 — {e(manifest.project)}</h1>
<div class="meta">실행 {e(manifest.run_id)} · 수집 {e(manifest.started_at)} ({e(manifest.duration_sec)}초) · 검사 {e(report.created_at)} ·
도구 {e(__version__)} · 설정 해시 {e(report.config_sha256[:12])}</div></header>
<main>
<div class="notice">{lead} 규칙 기반 판정이며,
"확인 필요"는 결함이 아닐 수 있고, "근거 충돌"은 기획서와 디자인이 서로 달라 어느 쪽이 맞는지 사람이 정해야 하는 항목입니다. 결함 수는 브라우저·화면 크기가 달라도 같은 결함을 1건으로 묶은 수입니다.</div>
{warn}
<div class="counts"><div class="count">결함 묶음<b>{n_fail}</b></div><div class="count">근거 충돌 묶음<b>{n_conf}</b></div><div class="count">확인 필요 묶음<b>{n_rev}</b></div>{counts}</div>
{f'<div class="meta">꺼 둔 검사: {e(", ".join(report.disabled_checks))}</div>' if report.disabled_checks else ''}
<h2>결함·근거 충돌·확인 필요</h2>
<div class="filter"><label><input type="checkbox" value="FAIL" checked> 결함</label>
<label><input type="checkbox" value="SOURCE_CONFLICT" checked> 근거 충돌</label>
<label><input type="checkbox" value="REVIEW_REQUIRED" checked> 확인 필요</label></div>
{ai_note}{cards}
<h2>검사 범위</h2>
<details open><summary>검사 × 화면/브라우저/크기 판정표</summary>{_coverage_table(report, manifest.shared)}{shared_note}</details>
{_trace_table(report)}
</main><script>{JS}</script></body></html>"""


def build_report(run_dir: Path) -> tuple[Path, list[Defect]]:
    manifest = RunManifest.model_validate_json((run_dir / "run.json").read_text(encoding="utf-8"))
    checks_path = run_dir / "checks.json"
    if not checks_path.exists():
        raise FileNotFoundError("checks.json 없음 — 먼저 check를 실행하세요")
    report = CheckReport.model_validate_json(checks_path.read_text(encoding="utf-8"))
    defects = build_defects(run_dir, report)
    (run_dir / "defects.json").write_text(json.dumps({
        "run_id": manifest.run_id, "project": manifest.project,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "defects": [d.model_dump() for d in defects]}, ensure_ascii=False, indent=1), encoding="utf-8")
    out = run_dir / "report.html"
    out.write_text(render_html(manifest, report, defects), encoding="utf-8")
    return out, defects
