"""Jira 티켓 초안 (Phase 5, 2026-12-10) — Markdown과 Jira CSV 가져오기용 파일만 만든다. Jira를 호출하지 않는다.

- 결함 묶음 1건 = 초안 1건. 기본은 FAIL·근거 충돌만(확인 필요는 사람이 결함으로 판단한 뒤 올림 — 옵션으로 포함 가능).
- 내용은 리포트에 있는 사실만: 규칙, 기대·실제, 재현 정보, 발생 환경, 근거, 요구사항·TC, 증빙 이미지 경로.
- 에뮬레이션 결과임을 본문에 명시. 우선순위는 심각도에서 기계적으로 옮김(사람이 조정).
"""

import csv
import json
from pathlib import Path

PRIORITY = {"high": "High", "medium": "Medium", "low": "Low"}
STATUS_KO = {"FAIL": "결함", "SOURCE_CONFLICT": "근거 충돌", "REVIEW_REQUIRED": "확인 필요"}


def _summary(d: dict) -> str:
    """제목은 짧게 — 판정 메시지의 첫 부분(" — " 앞)만. 자세한 이유는 본문에."""
    head = d["title"].split(" — ")[0].strip()
    s = f"[{d['screen_name']}] {head}"
    return s if len(s) <= 120 else s[:119] + "…"


def _body(d: dict, run_id: str, image_info: dict | None = None) -> str:
    envs = sorted({f"{o['browser']}/{o['viewport']}" for o in d["occurrences"]})
    lines = [
        f"판정 내용: {d['title']}",
        "",
        f"*AutoUI QA {d['defect_id']}* (실행 {run_id}) — 판정: {STATUS_KO.get(d['status'], d['status'])}, "
        f"심각도 {d['severity']}, 신뢰도 {d['confidence']}",
        "",
        f"규칙: {d['check_id']} — {d['rule']}",
    ]
    if d.get("expected"):
        lines.append(f"기대: {d['expected']}")
    actuals = sorted({o["actual"] for o in d["occurrences"] if o.get("actual")})
    if actuals:
        lines.append("실제: " + " / ".join(actuals[:3]))
    if d.get("selector"):
        lines.append(f"요소: {d['selector']}")
    image = image_info is not None
    if d["repro"]:
        lines += ["", "재현 절차:" if image else "재현 정보:"] + [f"{i}. {x}" for i, x in enumerate(d["repro"], 1)]
    else:
        lines += ["", "재현 절차 입력 없음(지어내지 않음) — 등록 전 작성 필요"]
    if image:
        m = image_info.get("meta") or {}
        env = " · ".join(f"{label}: {m.get(k) or '미확인'}" for k, label in
                         (("os", "OS"), ("browser", "브라우저"), ("device", "기기"), ("resolution", "해상도"),
                          ("environment", "테스트 환경"), ("app_version", "앱 버전")))
        lines += ["", f"테스트 환경(입력값): {env}", f"사전 조건: {m.get('preconditions') or '입력 없음'}",
                  "검증 방식: 사람이 캡처한 이미지 규칙 분석(글자는 OCR — 오독 가능), AI 추론 사용 안 함"]
    else:
        lines += ["", f"발생 환경 {len(envs)}곳: {', '.join(envs)} (Playwright 에뮬레이션 — 실기기·실제 Safari 아님)"]
    ev = [e for e in d.get("evidence", []) if e["type"] != "RULE"]
    if ev:
        lines += ["", "근거:"] + [f"- {e['type']} {e['ref']}: {e.get('quote') or ''}"[:300] for e in ev]
    if d.get("requirement_ids"):
        lines += ["", f"요구사항: {', '.join(d['requirement_ids'])}"
                  + (f" · TC: {', '.join(d['tc_ids'])}" if d.get("tc_ids") else "")]
    imgs = [o["evidence_image"] for o in d["occurrences"] if o.get("evidence_image")]
    if image:
        files = image_info.get("files") or {}
        imgs = [image_info["original"]] + [v for v in (files.get("annotated"), files.get("comparison"), files.get("diff")) if v] + imgs
        loc = d.get("location") or {}
        if loc.get("number"):
            lines += ["", f"표시 이미지 번호: {loc['number']}"]
    if imgs:
        lines += ["", "증빙 이미지(실행 폴더 기준, 첨부 필요): " + ", ".join(imgs)]
    return "\n".join(lines)


def export_jira(run_dir: Path, out_dir: Path, statuses: set[str]) -> tuple[Path, Path, int]:
    data = json.loads((run_dir / "defects.json").read_text(encoding="utf-8"))
    run_id = data["run_id"]
    picked = [d for d in data["defects"] if d["status"] in statuses]
    image_info = None
    if (run_dir / "image_meta.json").exists():  # 오류 이미지 분석 실행
        image_info = json.loads((run_dir / "image_meta.json").read_text(encoding="utf-8"))
        originals = sorted((run_dir / "input").glob("original*"))
        image_info["original"] = f"input/{originals[0].name}" if originals else "원본 없음"
        image_info["files"] = (data.get("image") or {}).get("files") or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    md, csv_path = out_dir / f"jira_drafts_{run_id}.md", out_dir / f"jira_drafts_{run_id}.csv"
    for p in (md, csv_path):
        if p.exists():
            raise FileExistsError(f"이미 있습니다: {p}")
    parts = [f"# Jira 티켓 초안 — AutoUI QA 실행 {run_id}", "",
             f"{len(picked)}건. 등록 전 사람이 확인·수정. 이 파일은 Jira에 아무것도 보내지 않았습니다.", ""]
    for d in picked:
        parts += [f"## {d['defect_id']} {_summary(d)}", "", f"우선순위(초안): {PRIORITY.get(d['severity'], 'Medium')}", "",
                  _body(d, run_id, image_info), ""]
    md.write_text("\n".join(parts), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:  # Excel·Jira 가져오기 둘 다 한글 깨짐 없게
        w = csv.writer(f)
        w.writerow(["Summary", "Issue Type", "Priority", "Labels", "Description"])
        for d in picked:
            labels = " ".join(["autouiqa", d["check_id"].lower(), d["status"].lower()])
            w.writerow([_summary(d), "Bug", PRIORITY.get(d["severity"], "Medium"), labels, _body(d, run_id, image_info)])
    return md, csv_path, len(picked)
