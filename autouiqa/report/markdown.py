"""오류 이미지 결함 리포트 report.md — Jira 필수 항목 형식 (Defect Image Analysis Phase 5, 2026-12-11).

작성 원칙(요구서 7절)
- 이미지·기준 자료에서 확인한 사실만 적는다. AI 추론은 따로 표시(지금은 사용 안 함).
- 재현 절차·사전 조건·환경은 입력된 값만. 없으면 "입력 없음"/"미확인" — 지어내지 않는다.
- 기대 결과는 기획서 인용·Figma 시안·입력된 정상 이미지에서만. 없으면 "기준 자료 없음".
- 심각도·우선순위는 제안. Jira 등록은 하지 않는다(사용자 승인 후 별도).
"""

from __future__ import annotations

import json
from pathlib import Path

from autouiqa.models import Capture, CheckReport

STATUS_KO = {"FAIL": "결함", "REVIEW_REQUIRED": "확인 필요", "SOURCE_CONFLICT": "근거 충돌", "BLOCKED": "판정 불가",
             "PASS": "통과", "NOT_APPLICABLE": "해당 없음", "SKIPPED": "건너뜀"}
PRIORITY = {"high": "High", "medium": "Medium", "low": "Low"}
TYPE = {
    "SPEC-TEXT": "텍스트 — 기획서 문구 불일치·누락",
    "DESIGN-TEXT": "텍스트 — 시안 문구 불일치·누락(오탈자 포함)",
    "DESIGN-COLOR": "텍스트 — 글자 색상 불일치",
    "DESIGN-POSITION": "UI·레이아웃 — 위치 불일치",
    "VISUAL-DIFF": "UI·레이아웃 — 정상 이미지와 다른 영역",
    "TEXT-BROKEN-CHAR": "텍스트 — 깨진 문자",
}
METHOD = {
    "SPEC-TEXT": "OCR 글자를 기획서 인용 문구와 비교(NFKC 정규화·단어 경계)",
    "DESIGN-TEXT": "OCR 글자를 Figma 시안 글자와 비교(위치·같은 글자 순서 짝)",
    "DESIGN-COLOR": "글자 픽셀에서 추정한 색을 Figma 색과 비교(ΔE)",
    "DESIGN-POSITION": "OCR 글자 위치를 Figma 위치와 비교",
    "VISUAL-DIFF": "정상 이미지와 픽셀 비교",
    "TEXT-BROKEN-CHAR": "OCR 글자에서 깨진 문자 탐지",
}
OCR_BASED = {"SPEC-TEXT", "DESIGN-TEXT", "DESIGN-POSITION", "TEXT-BROKEN-CHAR"}
ENV = [("os", "OS"), ("browser", "브라우저"), ("device", "기기"), ("resolution", "해상도"),
       ("environment", "테스트 환경"), ("app_version", "앱 버전")]


def _spec_line(info: dict) -> str:
    files, refs = info.get("spec_files") or [], info.get("spec_refs") or []
    if not files:
        return "없음"
    return f"{', '.join(files)} — " + (f"절 {', '.join(refs)}" if refs else "절 지정 없음(--spec-ref 없으면 문구 대조 안 함)")


def _ai_summary(ai: dict | None) -> str:
    if not ai:
        return "- AI 추론: 사용 안 함 (규칙 기반 결과만)"
    return (f"- AI 보조: {ai.get('provider')} — 호출 {ai.get('calls', 0)}회 · 캐시 {ai.get('cache_hits', 0)}회 · 실패 "
            f"{ai.get('errors', 0)}회 · 상한으로 건너뜀 {ai.get('skipped_by_limit', 0) + ai.get('skipped_by_daily_cap', 0)}건 · "
            f"토큰 입력 {ai.get('input_tokens', 0)}/출력 {ai.get('output_tokens', 0)} · 추정 {ai.get('est_cost_krw', ai.get('cost_krw'))}원 "
            f"({ai.get('cost_note') or ''}). AI 의견은 참고용이며 판정을 바꾸지 않았습니다")


def _env_line(meta: dict) -> str:
    return " · ".join(f"{label}: {meta.get(k) or '미확인'}" for k, label in ENV)


def _expected(d: dict, figma: str | None) -> str:
    cid, exp = d["check_id"], d.get("expected")
    specs = [e for e in d.get("evidence", []) if e["type"] == "SPECIFICATION"]
    if cid == "SPEC-TEXT" and exp:
        src = f" (기획서 {specs[0]['ref']})" if specs else " (기획서)"
        return f"'{exp}'{src}"
    if cid.startswith("DESIGN-") and exp:
        return f"{exp} (Figma 시안 {figma or '프레임 미지정'})"
    if cid == "VISUAL-DIFF":
        return "입력된 정상 이미지(baseline.png)의 같은 자리와 같은 모습 (정상 이미지 기준)"
    return "기준 자료 없음 — 지어내지 않음"


def _checks_needed(d: dict, meta: dict, steps: list[str]) -> list[str]:
    out = []
    if d["status"] == "REVIEW_REQUIRED":
        why = d["title"].split(" — ", 1)[1] if " — " in d["title"] else "규칙상 확정할 근거가 부족함"
        out.append(f"결함 여부 확인 필요: {why}")
    if d["status"] == "SOURCE_CONFLICT":
        out.append("기획서와 시안이 서로 다름 — 어느 쪽이 맞는지 기획·디자인 확인")
    if d["check_id"] in OCR_BASED:
        out.append("글자는 OCR로 읽은 값 — 원본 이미지로 실제 글자 확인")
    if d["check_id"] == "DESIGN-COLOR":
        out.append("색은 이미지 픽셀에서 추정한 값(압축·안티앨리어싱 영향) — 시안이 최신인지 확인")
    if d.get("confidence") == "low":
        out.append("신뢰도 낮음(규칙의 참고값, 검출 확률 아님)")
    if not steps:
        out.append("재현 절차 입력 없음 — 재현 절차 작성 필요")
    missing = [label for k, label in ENV if not meta.get(k)]
    if missing:
        out.append("테스트 환경 미확인: " + ", ".join(missing))
    return out


def _places(d: dict) -> str:
    loc = d.get("location") or {}
    ps = [p for p in loc.get("places", []) if p.get("bbox_px")]
    if not ps:
        return "위치 없음(페이지 단위)"
    head = ", ".join(f"[{','.join(map(str, p['bbox_px']))}]" for p in ps[:6]) + (" …" if len(ps) > 6 else "")
    norm = ", ".join(f"[{','.join(f'{v:.4f}' for v in p['bbox_norm'])}]" for p in ps[:6])
    return f"{len(ps)}곳 — 픽셀 x,y,w,h {head} · 정규화 {norm}"


def render_report_md(run_dir: Path) -> str:
    data = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))
    info = json.loads((run_dir / "image_meta.json").read_text(encoding="utf-8"))
    cap = Capture.model_validate_json((run_dir / "capture.json").read_text(encoding="utf-8"))
    report = CheckReport.model_validate_json((run_dir / "checks.json").read_text(encoding="utf-8"))
    meta = info.get("meta") or {}
    defects = data["defects"]
    steps = defects[0]["repro"] if defects else []
    originals = sorted((run_dir / "input").glob("original*")) if (run_dir / "input").exists() else []
    original = f"input/{originals[0].name}" if originals else "없음"
    figma = info.get("figma_node")
    files = (data.get("image") or {}).get("files") or {}

    L = [f"# 오류 이미지 결함 리포트 — {data['run_id']}", "",
         "> 사람이 캡처한 이미지를 규칙으로 분석한 초안입니다. **Jira에 등록하지 않았습니다**(등록은 사용자 승인 후). "
         "심각도·우선순위는 제안이며, 글자는 OCR로 읽은 값(오독 가능)입니다.", ""]
    if cap.status != "OK":
        L += [f"- 입력 이미지: `{info.get('input')}` — **BLOCKED**(판정 불가): {cap.reason}", ""]
    n = {s: sum(1 for d in defects if d["status"] == s) for s in ("FAIL", "SOURCE_CONFLICT", "REVIEW_REQUIRED")}
    L += ["## 요약", "",
          f"- 입력 이미지: `{info.get('input')}` (sha256 `{(info.get('sha256_input') or '')[:16]}`)",
          f"- 결함 {n['FAIL']}건 · 근거 충돌 {n['SOURCE_CONFLICT']}건 · 확인 필요 {n['REVIEW_REQUIRED']}건 "
          f"(같은 원인은 1건으로 묶음) — 아래 '검사하지 못한 항목'은 통과가 아님"
          if defects else "- 결함 0건 · 확인 필요 0건 — 아래 '검사하지 못한 항목'은 통과가 아님",
          "- 개별 판정: " + ", ".join(f"{STATUS_KO.get(k, k)} {v}" for k, v in sorted(report.counts.items())),
          f"- 기준 자료: 기획서 {_spec_line(info)}"
          f" · Figma {'프레임 ' + figma if figma else '없음'} · 정상 이미지 {'있음' if info.get('baseline') else '없음'}",
          f"- 테스트 환경(입력값): {_env_line(meta)}",
          f"- 오류 설명(입력값): {meta.get('description') or '입력 없음'}",
          _ai_summary(report.ai_usage), ""]

    for i, d in enumerate(defects, 1):
        actuals = sorted({o["actual"] for o in d["occurrences"] if o.get("actual")})
        reqs = d.get("requirement_ids") or []
        spec_refs = [e["ref"] for e in d.get("evidence", []) if e["type"] == "SPECIFICATION"]
        ev = [f"규칙 {d['check_id']}: {d['rule']}"] + \
             [f"{e['type']} {e['ref']}" + (f": {e['quote']}" if e.get("quote") else "") for e in d.get("evidence", [])
              if e["type"] not in ("RULE", "AI_SUGGESTED")]
        ai_ev = [e for e in d.get("evidence", []) if e["type"] == "AI_SUGGESTED"]
        ai_line = ("AI 추론(참고 — 판정 바꾸지 않음, 사실 아님): " + " / ".join(e["quote"] for e in ai_ev)) if ai_ev \
            else "AI 추론: 사용 안 함"
        method = METHOD.get(d["check_id"], "규칙 기반")
        if any(e["type"] == "BASELINE" for e in d.get("evidence", [])) or "정상 이미지" in d["title"]:
            method += " + 정상 이미지 대조"
        L += [f"## {d['defect_id']} {d['title'].split(' — ')[0]}", "",
              f"- **결함 ID**: {d['defect_id']}",
              f"- **결함 제목**: [{d['screen_name']}] {d['title'].split(' — ')[0]}",
              f"- **결함 유형**: {TYPE.get(d['check_id'], d['check_id'])} · 판정 {STATUS_KO.get(d['status'], d['status'])}",
              f"- **발생 화면**: {d['screen_name']} (입력 이미지 `{info.get('input')}`)",
              f"- **테스트 환경**: {_env_line(meta)}",
              f"- **사전 조건**: {meta.get('preconditions') or '사전 조건 입력 없음'}",
              "- **재현 절차**: " + ("" if steps else "재현 절차 입력 없음(지어내지 않음)")]
        L += [f"  {k}. {s}" for k, s in enumerate(steps, 1)]
        L += [f"- **실제 결과**: {d['title']}" + (f" (읽은 값: {' / '.join(actuals[:3])})" if actuals else ""),
              f"- **기대 결과**: {_expected(d, figma)}",
              "- **결함 판단 근거**:"] + [f"  - {x[:300]}" for x in ev] + [
              f"- **관련 기획서 요구사항 ID**: {', '.join(reqs) if reqs else (', '.join(spec_refs) if spec_refs else '없음')}",
              f"- **관련 Figma Frame**: {figma if figma and d['check_id'].startswith('DESIGN-') else '해당 없음'}",
              f"- **심각도 제안**: {d['severity']} / 우선순위 제안 {PRIORITY.get(d['severity'], 'Medium')} (사람이 확정)",
              f"- **검증 방식**: 규칙 — {method} · 신뢰도 {d['confidence']}(참고값) · {ai_line}",
              f"- **원본 이미지**: `{original}` (수정하지 않음)",
              f"- **오류 위치 표시 이미지**: `{files.get('annotated') or '없음'}` 번호 {i} — {_places(d)}"
              + (f" · 비교 `{files['comparison']}`" if files.get("comparison") else "")
              + (f" · 차이 `{files['diff']}`" if files.get("diff") else ""),
              "- **확인 필요 사항**:"] + [f"  - {x}" for x in _checks_needed(d, meta, steps)] + [""]

    na = [r for r in report.results if r.status == "NOT_APPLICABLE"]
    blocked = [r for r in report.results if r.status == "BLOCKED"]
    L += ["## 검사하지 못한 항목 (통과 아님)", ""]
    L += [f"- {r.check_id}: {r.message}" for r in blocked + na] or ["- 없음"]
    return "\n".join(L) + "\n"


def write_report_md(run_dir: Path) -> Path:
    out = run_dir / "report.md"
    out.write_text(render_report_md(run_dir), encoding="utf-8")
    return out
