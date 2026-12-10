"""검사 실행 (Phase 1-3, 2026-12-10): run 폴더의 capture JSON을 읽어 규칙을 돌리고 checks.json을 쓴다."""

import hashlib
from datetime import datetime
from pathlib import Path

from autouiqa import __version__
from autouiqa.checks.rules import DOM_CHECKS, make
from autouiqa.checks.design import check_design
from autouiqa.checks.a11y import check_axe
from autouiqa.checks.responsive import check_responsive
from autouiqa.checks.spec_text import check_spec_text
from autouiqa.checks.visual import check_visual
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture, CheckReport, CheckResult, RunManifest

ALL_CHECKS = {**DOM_CHECKS, "RESPONSIVE": check_responsive, "A11Y": check_axe, "SPEC-TEXT": check_spec_text, "DESIGN": check_design}
# 검사 그룹 → 실제로 나오는 check_id (disabled에 어느 쪽을 써도 되게)
CHECK_IDS = {
    "TEXT-TRUNCATION": ["TEXT-TRUNCATION"],
    "LAYOUT": ["LAYOUT-MOBILE-VIEWPORT", "LAYOUT-HSCROLL", "LAYOUT-OFFSCREEN"],
    "TEXT-BROKEN-CHAR": ["TEXT-BROKEN-CHAR", "TEXT-DOUBLE-SPACE"],
    "IMAGE": ["IMAGE-LOAD", "IMAGE-RATIO", "IMAGE-ALT"],
    "RUNTIME-ERROR": ["RUNTIME-ERROR"],
    "SPEC-TEXT": ["SPEC-TEXT"],
    "DESIGN": ["DESIGN-TEXT", "DESIGN-FONT", "DESIGN-COLOR", "DESIGN-SIZE", "DESIGN-POSITION"],
    "VISUAL": ["VISUAL-DIFF"],
    "RESPONSIVE": ["LAYOUT-TEXT-OVERLAP", "A11Y-TOUCH-TARGET"],
    "A11Y": ["A11Y-AXE"],
}

# 화면(상태)마다 기대값이 다른 검사 — 같은 페이지를 공유해도 화면별로 돌림
SCREEN_SPECIFIC = {"SPEC-TEXT", "DESIGN"}

_CAPTURE_TO_STATUS = {"SKIPPED": "SKIPPED", "BLOCKED": "BLOCKED", "FAILED": "BLOCKED"}


def check_capture(cap: Capture, config: ProjectConfig, rel: str) -> list[CheckResult]:
    if cap.status != "OK":
        return [make("CAPTURE", "수집이 안 된 화면은 판정하지 않음", cap, rel, _CAPTURE_TO_STATUS[cap.status],
                     f"수집 {cap.status}: {cap.reason or ''}", target="capture")]
    disabled = set(config.checks.disabled)
    out = []
    for group, fn in ALL_CHECKS.items():
        if group in disabled:
            continue
        if cap.shared_from and group not in SCREEN_SPECIFIC:
            continue  # 같은 페이지의 페이지 단위 검사는 먼저 수집한 화면에서 1번만(반복 집계 방지)
        out.extend(r for r in fn(cap, config, rel) if r.check_id not in disabled)
    return out


def run_checks(config: ProjectConfig, run_dir: Path, config_path: Path | None = None) -> CheckReport:
    manifest = RunManifest.model_validate_json((run_dir / "run.json").read_text(encoding="utf-8"))
    results = []
    for rel in manifest.captures:
        cap = Capture.model_validate_json((run_dir / rel).read_text(encoding="utf-8"))
        results.extend(check_capture(cap, config, rel))
        # 시각 회귀는 스크린샷 파일이 필요해 run 폴더를 받음. 같은 페이지 공유 capture는 먼저 연 화면에서 1번
        if cap.status == "OK" and not cap.shared_from and not {"VISUAL", "VISUAL-DIFF"} & set(config.checks.disabled):
            results.extend(check_visual(cap, config, rel, run_dir))
    trace = []
    if config.sources.autotc_results:  # AutoTC 요구사항·TC 번호 연결(파일 연동)
        from autouiqa.sources.autotc import annotate, load_requirements
        results, trace = annotate(results, load_requirements(config.sources.autotc_results))
    cfg_hash = hashlib.sha256(config_path.read_bytes()).hexdigest() if config_path and config_path.exists() else ""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    report = CheckReport(run_id=manifest.run_id, config_sha256=cfg_hash,
                         config_matches_run=(cfg_hash == manifest.config_sha256),
                         tool_version=__version__, created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                         disabled_checks=list(config.checks.disabled), counts=counts, results=results,
                         traceability=trace)
    (run_dir / "checks.json").write_text(report.model_dump_json(indent=1), encoding="utf-8")
    return report


def group_failures(results: list[CheckResult]) -> dict[str, list[CheckResult]]:
    """브라우저·viewport가 달라도 같은 결함(fingerprint)은 한 묶음 — 리포트(1-4)에서 1건으로 셈."""
    groups: dict[str, list[CheckResult]] = {}
    for r in results:
        if r.status in ("FAIL", "SOURCE_CONFLICT", "REVIEW_REQUIRED"):
            groups.setdefault(r.fingerprint, []).append(r)
    return groups


def dump_summary(report: CheckReport) -> str:
    groups = group_failures(report.results)
    lines = [f"검사 결과 {report.counts}  (같은 결함 묶음 {len(groups)}건)"]
    if not report.config_matches_run:
        lines.append("  [주의] 수집할 때와 설정 파일이 다릅니다 — 결과 해석 주의")
    order = {"FAIL": 0, "SOURCE_CONFLICT": 1, "REVIEW_REQUIRED": 2}
    worst = {fp: min(rs, key=lambda x: order[x.status]) for fp, rs in groups.items()}  # 묶음 안에서 가장 나쁜 판정
    for fp, rs in sorted(groups.items(), key=lambda kv: (order[worst[kv[0]].status], worst[kv[0]].check_id)):
        r = worst[fp]
        where = sorted({f"{x.browser}/{x.viewport}" for x in rs})
        lines.append(f"  [{r.status}] {r.check_id} {r.screen_id}: {r.message}  ({len(where)}곳: {', '.join(where[:4])}{'…' if len(where) > 4 else ''})")
    return "\n".join(lines)

